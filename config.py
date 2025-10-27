"""
Configuration for the bot, including constants, enums, and secrets.
"""
import os
from dotenv import load_dotenv

from models import CatalogItem, Shopkeeper
from enums import Category

load_dotenv()


class BotConfig:
    """Central configuration for the bot"""
    # Catalogs
    CATALOGS = {
        Category.STATIONERY: {
            "S1": CatalogItem("Notebook", 10), "S2": CatalogItem("Pen", 5),
            "S3": CatalogItem("Pencil", 3), "S4": CatalogItem("Eraser", 2),
            "S5": CatalogItem("Marker", 15)
        },
        Category.GROCERY: {
            "G1": CatalogItem("Milk (1L)", 60), "G2": CatalogItem("Bread", 40),
            "G3": CatalogItem("Eggs (6 pack)", 70)
        },
        Category.MEDICAL: {
            "M1": CatalogItem("Band-Aid (10 pack)", 25), "M2": CatalogItem("Antiseptic Wipes", 80),
            "M3": CatalogItem("Paracetamol", 30)
        }
    }

    # Shopkeepers
    SHOPKEEPERS = {
        Category.STATIONERY: [Shopkeeper(8313602705, '8072678080'), Shopkeeper(5365057597, '9500602639')],
        Category.GROCERY: [Shopkeeper(8313602705, '9042394423')],
        Category.MEDICAL: [Shopkeeper(8313602705, '9626902087')],
        Category.PRINTOUT: [Shopkeeper(8313602705, '8300646606')]
    }

    # Email Configuration for OTP
    SENDER_EMAIL = os.getenv("SENDER_EMAIL")
    SENDER_APP_PASSWORD = os.getenv("SENDER_APP_PASSWORD")

    # College Email Domain
    EMAIL_DOMAIN = "@iiitt.ac.in"

    # Pricing
    PRICE_BW_PER_PAGE = 10
    PRICE_COLOR_PER_PAGE = 15
    DELIVERY_FEE_BULK = 7
    DELIVERY_FEE_INSTANT = 12
    PENALTY_FEE = 50
    MIN_ORDER_BULK = 40
    MIN_ORDER_INSTANT = 30

    # IDs
    COMPLAINT_CHANNEL_ID = 8313602705
    FEEDBACK_CHANNEL_ID = 8313602705
    ORDER_LOG_CHANNEL_ID = 8313602705
    ADMIN_IDS = [8313602705]

    # Bot Token & URLs
    TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
    WEB_APP_URL = os.getenv("WEB_APP_URL")
    MONGO_URI = os.getenv("MONGO_URI")
