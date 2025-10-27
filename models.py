"""
Data models for the bot application.
"""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Dict, Optional, Set

from enums import Category, DeliveryType, OrderStatus, PrintoutColor, PrintoutSides


@dataclass
class Shopkeeper:
    """Represents a shopkeeper in the system"""
    id: int
    phone: str


@dataclass
class CatalogItem:
    """Represents an item in the catalog"""
    name: str
    price: int


@dataclass
class PrintoutDetails:
    """Details for a printout order"""
    color: PrintoutColor
    sides: PrintoutSides
    file_id: str
    file_name: str
    pages: int


@dataclass
class Order:
    """Represents a customer order"""
    order_id: str
    user_id: int
    category: Category
    delivery_type: DeliveryType
    items: Dict[str, int] = field(default_factory=dict)
    delivery_time: Optional[str] = None
    printout_details: Optional[PrintoutDetails] = None
    total_cost: int = 0
    status: OrderStatus = OrderStatus.PENDING
    is_accepted: bool = False  # Flag to track if any shopkeeper accepted
    approved_by: Optional[str] = None
    shopkeeper_msg_ids: Dict[str, int] = field(default_factory=dict)
    rejections: Set[str] = field(default_factory=set)
    created_at: datetime = field(default_factory=datetime.now)

    def to_dict(self):
        """Converts Order to a DB-safe dictionary."""
        data = asdict(self)
        data['category'] = self.category.value
        data['delivery_type'] = self.delivery_type.value
        data['status'] = self.status.value

        if self.printout_details:
            data['printout_details']['color'] = self.printout_details.color.value
            data['printout_details']['sides'] = self.printout_details.sides.value

        data['_id'] = data.pop('order_id')
        return data

    @staticmethod
    def from_dict(data: dict):
        """Converts DB dict back to Order object."""
        data['category'] = Category(data['category'])
        data['delivery_type'] = DeliveryType(data['delivery_type'])
        data['status'] = OrderStatus(data['status'])

        if data.get('printout_details'):
            data['printout_details']['color'] = PrintoutColor(data['printout_details']['color'])
            data['printout_details']['sides'] = PrintoutSides(data['printout_details']['sides'])
            data['printout_details'] = PrintoutDetails(**data['printout_details'])

        data['order_id'] = data.pop('_id')

        fields = {f.name for f in Order.__dataclass_fields__}
        cleaned_data = {k: v for k, v in data.items() if k in fields}

        return Order(**cleaned_data)


@dataclass
class UserProfile:
    """Represents a user profile"""
    user_id: int
    email: str
    name: str
    phone: str
    strikes: int = 0
    otp: Optional[str] = None
    login_otp: Optional[str] = None
    current_order: Optional[Order] = None
    last_order: Optional[Order] = None

    def to_dict(self) -> dict:
        """Converts UserProfile to a DB-safe dictionary."""
        data = asdict(self, dict_factory=lambda x: {
            k: v for (k, v) in x
            if k not in ['current_order', 'last_order']
        })
        data['_id'] = data.pop('user_id')
        return data

    @staticmethod
    def from_dict(data: dict):
        """Converts DB dict back to UserProfile object."""
        if '_id' in data:
            data['user_id'] = data.pop('_id')

        defined_fields = {f.name for f in UserProfile.__dataclass_fields__.values()}
        cleaned_data = {k: v for k, v in data.items() if k in defined_fields}
        return UserProfile(**cleaned_data)
