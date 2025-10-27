"""
Enum definitions for the bot application.
"""
from enum import Enum, IntEnum


class DeliveryType(Enum):
    INSTANT = "Instant"
    BULK = "Bulk"


class OrderStatus(Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    NOT_ARRIVED = "not_arrived"


class Category(Enum):
    STATIONERY = "stationery"
    GROCERY = "grocery"
    MEDICAL = "medical"
    PRINTOUT = "printout"


class PrintoutColor(Enum):
    COLOR = "p_color"
    BW = "p_bw"


class PrintoutSides(Enum):
    SINGLE = "p_single"
    DOUBLE = "p_double"


class States(IntEnum):
    """Conversation states"""
    EMAIL, OTP, NAME, PHONE, DELIVERY_TYPE, BULK_TIME, CATEGORY, ORDER, CONFIRM, \
    PRINTOUT_COLOR, PRINTOUT_SIDES, PRINTOUT_UPLOAD, DUPLICATE_EMAIL, LOGIN_OTP, \
    FEEDBACK_TEXT, COMPLAINT_TEXT, EMAIL_CONFIRM, PHONE_CONFIRM = range(18)