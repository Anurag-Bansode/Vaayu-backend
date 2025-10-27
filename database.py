"""
Handles database connection and data access logic.
"""
from datetime import datetime
import logging
from typing import Dict, Optional

import certifi
from pymongo import MongoClient

from config import BotConfig
from enums import Category, DeliveryType
from models import Order, UserProfile

logger = logging.getLogger(__name__)


def get_db_connection():
    """Establishes and returns a MongoDB database connection."""
    client = MongoClient(BotConfig.MONGO_URI, tlsCAFile=certifi.where())
    return client.get_database()


db = get_db_connection()


class DataStore:
    """Manages user profiles and orders"""

    def __init__(self, db_conn):
        self.db = db_conn
        self.users: Dict[int, UserProfile] = {}  # In-memory cache for active users
        self.is_raining: bool = False
        logger.info("DataStore initialized.")

    def get_user(self, user_id: int) -> Optional[UserProfile]:
        """Get user profile by ID (from cache or DB)"""
        if user_id in self.users:
            logger.debug(f"Cache hit for user_id: {user_id}")
            return self.users.get(user_id)

        logger.debug(f"Cache miss for user_id: {user_id}. Fetching from DB.")
        user_data = self.db.users.find_one({"_id": user_id})
        if user_data:
            user_profile = UserProfile.from_dict(user_data)
            logger.info(f"Loaded user {user_id} from DB into cache.")
            self.users[user_id] = user_profile
            return user_profile

        return None

    def create_user(self, user_id: int, email: str, otp: str) -> UserProfile:
        """Create or update user profile (upsert)"""
        user = UserProfile(user_id=user_id, email=email, name="", phone="", otp=otp)
        logger.info(f"Creating/upserting user profile for user_id: {user_id} with email: {email}")

        user_data_to_set = {"email": email, "otp": otp, "name": "", "phone": ""}

        self.db.users.update_one(
            {"_id": user_id},
            {
                "$set": user_data_to_set,
                "$setOnInsert": {"strikes": 0}
            },
            upsert=True
        )

        cached_user = self.users.get(user_id)
        if cached_user:
            cached_user.email = email
            cached_user.otp = otp
        else:
            self.users[user_id] = user

        return user

    def update_user(self, user: UserProfile):
        """Helper to save user updates to DB"""
        user_dict = user.to_dict()
        logger.info(f"Updating user {user.user_id} in the database.")
        self.db.users.update_one({"_id": user.user_id}, {"$set": user_dict})

    def get_user_by_email(self, email: str) -> Optional[UserProfile]:
        """Find user by email (from DB)"""
        user_data = self.db.users.find_one({"email": email})
        if user_data:
            return self.get_user(user_data['_id'])
        return None

    def get_user_by_phone(self, phone: str) -> Optional[UserProfile]:
        """Find user by phone (from DB)"""
        user_data = self.db.users.find_one({"phone": phone})
        if user_data:
            return self.get_user(user_data['_id'])
        return None

    def create_order(self, user_id: int, category: Category, delivery_type: DeliveryType) -> Order:
        """Create new order (in memory only for now)"""
        order_id = f"ORD_{user_id}_{int(datetime.now().timestamp())}"
        order = Order(order_id=order_id, user_id=user_id, category=category, delivery_type=delivery_type)
        logger.info(f"Created new in-memory order {order_id} for user {user_id}.")
        user = self.get_user(user_id)
        if user:
            user.current_order = order
        return order

    def finalize_order(self, order_id: str):
        """Move order from current to last AND save to DB"""
        user_id = int(order_id.split('_')[1])
        user = self.get_user(user_id)

        if user and user.current_order and user.current_order.order_id == order_id:
            order = user.current_order
            logger.info(f"Finalizing current_order {order_id} for user {user_id}. Moving to last_order and inserting into DB.")
            self.db.orders.insert_one(order.to_dict())
            user.last_order = order
            user.current_order = None
        elif user and user.last_order and user.last_order.order_id == order_id:
            logger.info(f"Updating last_order {order_id} for user {user_id} in the database.")
            self.db.orders.update_one({"_id": order_id}, {"$set": user.last_order.to_dict()})
        else:
            logger.warning(f"Could not finalize order {order_id}: Not found in user's current or last order.")

    def get_order(self, order_id: str) -> Optional[Order]:
        """Get order by ID (from DB)"""
        logger.debug(f"Fetching order {order_id} from DB.")
        order_data = self.db.orders.find_one({"_id": order_id})
        if order_data:
            return Order.from_dict(order_data)
        return None
