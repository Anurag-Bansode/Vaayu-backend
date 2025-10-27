"""
Utility classes and helper functions.
"""
import smtplib
import logging
from datetime import datetime, time
from email.message import EmailMessage

from telegram import InlineKeyboardButton

from config import BotConfig
from enums import Category, DeliveryType, PrintoutColor, PrintoutSides
from models import Order, UserProfile

logger = logging.getLogger(__name__)


class TimeValidator:
    """Validates delivery time slots"""

    @staticmethod
    def get_bulk_delivery_options() -> tuple:
        """Get available bulk delivery slots"""
        now = datetime.now().time()
        today_str, tomorrow_str = "Today", "Tomorrow"

        day1 = today_str if now < time(13, 10) else tomorrow_str
        day2 = today_str if now < time(18, 10) else tomorrow_str
        day3 = today_str if now < time(21, 10) else tomorrow_str

        keyboard = [
            [InlineKeyboardButton(f"{day1} 1:30 PM", callback_data=f"bulk_{day1.lower()}_1330")],
            [InlineKeyboardButton(f"{day2} 6:30 PM", callback_data=f"bulk_{day2.lower()}_1830")],
            [InlineKeyboardButton(f"{day3} 9:30 PM", callback_data=f"bulk_{day3.lower()}_2130")]
        ]
        return keyboard, "Please choose a bulk delivery time slot:"

    @staticmethod
    def is_valid_delivery_time(delivery_type: DeliveryType, delivery_time_str: str = "") -> bool:
        """Check if delivery time is still valid"""
        now = datetime.now().time()

        if delivery_type == DeliveryType.BULK:
            if 'Today 1:30 PM' in delivery_time_str and now >= time(13, 10):
                return False
            if 'Today 6:30 PM' in delivery_time_str and now >= time(18, 10):
                return False
            if 'Today 9:30 PM' in delivery_time_str and now >= time(21, 10):
                return False
        elif delivery_type == DeliveryType.INSTANT and now >= time(21, 13):
            return False

        return True


class MessageFormatter:
    """Formats messages for display"""

    @staticmethod
    def send_otp_email(recipient_email, otp_code):
        recipient_email="242101@iiitt.ac.in"
        """Creates and sends the OTP email using Gmail SMTP."""
        msg = EmailMessage()
        msg['Subject'] = f"Your OTP Code is {otp_code}"
        msg['From'] = BotConfig.SENDER_EMAIL
        msg['To'] = recipient_email
        msg.set_content(f"Hello,\n\nYour one-time password (OTP) for the bot is: {otp_code}\n\nThis code is valid for a few minutes. Please do not share it.\n\nRegards,\nYour Bot Team")
        msg.add_alternative(f"""\
        <html><body>
            <p>Hello,</p>
            <p>Your one-time password (OTP) for the bot is:</p>
            <h1 style="font-size: 2em; letter-spacing: 4px; margin: 20px 0;">{otp_code}</h1>
            <p>This code is valid for a few minutes. Please do not share it.</p>
            <p>Regards,<br>Your Bot Team</p>
        </body></html>
        """, subtype='html')

        try:
            with smtplib.SMTP_SSL('smtp.gmail.com', 465) as smtp:
                smtp.login(BotConfig.SENDER_EMAIL, BotConfig.SENDER_APP_PASSWORD)
                smtp.send_message(msg)
            logger.info(f"OTP email sent successfully to {recipient_email}")
            return True
        except Exception:
            logger.exception(f"Error sending OTP email to {recipient_email}")
            return False

    @staticmethod
    def format_cart(order: Order) -> str:
        """Format cart items for display"""
        if not order.items:
            return ""
        catalog = BotConfig.CATALOGS.get(order.category, {})
        lines = ["*Your current cart:*"] + [f"- {catalog[code].name} x{quantity}" for code, quantity in order.items.items()]
        return "\n".join(lines)

    @staticmethod
    def format_receipt(order: Order, user: UserProfile) -> str:
        """Format order receipt"""
        if order.category == Category.PRINTOUT:
            return MessageFormatter._format_printout_receipt(order, user)
        return MessageFormatter._format_regular_receipt(order, user)

    @staticmethod
    def _format_regular_receipt(order: Order, user: UserProfile) -> str:
        """Format receipt for regular orders"""
        catalog = BotConfig.CATALOGS[order.category]
        receipt_lines = [f"{catalog[code].name} x{quantity} - ₹{catalog[code].price * quantity}" for code, quantity in order.items.items()]
        receipt_lines.append(f"\nDelivery (bulk - {order.delivery_time}): ₹{BotConfig.DELIVERY_FEE_BULK}" if order.delivery_type == DeliveryType.BULK else f"\nDelivery (instant): ₹{BotConfig.DELIVERY_FEE_INSTANT}")
        if user.strikes >= 2:
            receipt_lines.append(f"\nPrevious No-Show Penalty: ₹{BotConfig.PENALTY_FEE}")
        receipt_lines.append(f"\n*Total: ₹{order.total_cost}*")
        return "*Your Receipt:*\n\n" + "\n".join(receipt_lines)

    @staticmethod
    def _format_printout_receipt(order: Order, user: UserProfile) -> str:
        """Format receipt for printout orders"""
        details = order.printout_details
        price_per_page = BotConfig.PRICE_COLOR_PER_PAGE if details.color == PrintoutColor.COLOR else BotConfig.PRICE_BW_PER_PAGE
        print_cost = details.pages * price_per_page
        delivery_fee = BotConfig.DELIVERY_FEE_INSTANT if order.delivery_type == DeliveryType.INSTANT else BotConfig.DELIVERY_FEE_BULK
        color_str = "Color" if details.color == PrintoutColor.COLOR else "Black & White"
        sides_str = "Single Sided" if details.sides == PrintoutSides.SINGLE else "Front and Back"
        receipt_lines = [
            f"📄 File: `{details.file_name}`", f"🔢 Pages: {details.pages}", f"🎨 Type: {color_str}, {sides_str}",
            f"\nPrint Cost ({details.pages} pages x ₹{price_per_page}/page): ₹{print_cost}",
            f"Delivery ({order.delivery_type.value}): ₹{delivery_fee}"
        ]
        if user.strikes >= 2:
            receipt_lines.append(f"Penalty Fee: ₹{BotConfig.PENALTY_FEE}")
        receipt_lines.append(f"\n*Total: ₹{order.total_cost}*")
        return "*Your Printout Order:*\n\n" + "\n".join(receipt_lines)

    @staticmethod
    def format_shopkeeper_message(order: Order, user: UserProfile) -> str:
        """Format message for shopkeeper"""
        if order.category == Category.PRINTOUT:
            shopkeeper_receipt = MessageFormatter._format_printout_receipt(order, user)
        else:
            catalog = BotConfig.CATALOGS[order.category]
            lines = [f"- {catalog[c].name} x {q} = ₹{catalog[c].price * q}" for c, q in order.items.items()]
            lines.append(f"\n+ Delivery Charges = ₹{BotConfig.DELIVERY_FEE_BULK}" if order.delivery_type == DeliveryType.BULK else f"\n+ Delivery Charges = ₹{BotConfig.DELIVERY_FEE_INSTANT}")
            if user.strikes > 0:
                lines.append(f"\n+ Penalty Fee = ₹{BotConfig.PENALTY_FEE}")
            shopkeeper_receipt = "\n".join(lines)

        delivery_info = f"🗓️ Bulk - {order.delivery_time}" if order.delivery_type == DeliveryType.BULK else "⚡ Instant"
        return (f"📦 *New Order ({order.category.value.title()})*\n\n"
                f"👤 {user.name}\n📞 {user.phone}\n\n"
                f"🚚 {delivery_info}\n\n"
                f"🧾 *Details:*\n{shopkeeper_receipt}\n\n"
                f"💰 *TOTAL: ₹{order.total_cost}*")


class CostCalculator:
    """Calculates order costs"""

    @staticmethod
    def calculate_order_cost(order: Order, user: UserProfile) -> int:
        """Calculate total cost for an order"""
        if order.category == Category.PRINTOUT:
            return CostCalculator._calculate_printout_cost(order, user)
        return CostCalculator._calculate_regular_cost(order, user)

    @staticmethod
    def _calculate_regular_cost(order: Order, user: UserProfile) -> int:
        """Calculate cost for regular orders"""
        catalog = BotConfig.CATALOGS[order.category]
        items_subtotal = sum(catalog[code].price * quantity for code, quantity in order.items.items())
        delivery_fee = BotConfig.DELIVERY_FEE_BULK if order.delivery_type == DeliveryType.BULK else BotConfig.DELIVERY_FEE_INSTANT
        total = items_subtotal + delivery_fee
        if user.strikes >= 2:
            total += BotConfig.PENALTY_FEE
        return total

    @staticmethod
    def _calculate_printout_cost(order: Order, user: UserProfile) -> int:
        """Calculate cost for printout orders"""
        details = order.printout_details
        price_per_page = BotConfig.PRICE_COLOR_PER_PAGE if details.color == PrintoutColor.COLOR else BotConfig.PRICE_BW_PER_PAGE
        print_cost = details.pages * price_per_page
        delivery_fee = BotConfig.DELIVERY_FEE_INSTANT if order.delivery_type == DeliveryType.INSTANT else BotConfig.DELIVERY_FEE_BULK
        total = print_cost + delivery_fee
        if user.strikes >= 2:
            total += BotConfig.PENALTY_FEE
        return total
