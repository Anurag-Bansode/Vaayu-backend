"""
Business logic layer for managing orders and shopkeeper interactions.
"""
import logging
from typing import Dict

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

from config import BotConfig
from enums import Category, DeliveryType, OrderStatus
from database import DataStore
from models import Order, UserProfile
from utils import MessageFormatter

logger = logging.getLogger(__name__)


class OrderManager:
    """Manages order lifecycle and shopkeeper interactions"""

    def __init__(self, data_store: DataStore):
        self.data_store = data_store
        self.db = data_store.db
        logger.info("OrderManager initialized.")

    async def send_to_shopkeepers(self, order: Order, context: ContextTypes.DEFAULT_TYPE) -> Dict[str, int]:
        """Send order to all relevant shopkeepers"""
        user = self.data_store.get_user(order.user_id)
        shopkeepers = BotConfig.SHOPKEEPERS.get(order.category, [])
        message = MessageFormatter.format_shopkeeper_message(order, user)
        logger.info(f"Sending order {order.order_id} to {len(shopkeepers)} shopkeepers in category {order.category.value}.")

        msg_ids = {}
        for shop in shopkeepers:
            keyboard = InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ Approve", callback_data=f"approve_{order.user_id}_{shop.id}"),
                InlineKeyboardButton("❌ Reject", callback_data=f"reject_{order.user_id}_{shop.id}")
            ]])
            msg = await context.bot.send_message(chat_id=shop.id, text=message, parse_mode="Markdown", reply_markup=keyboard)
            msg_ids[str(shop.id)] = msg.message_id
            logger.info(f"Sent order {order.order_id} to shopkeeper {shop.id} (msg_id: {msg.message_id}).")

            if order.category == Category.PRINTOUT:
                await context.bot.send_document(chat_id=shop.id, document=order.printout_details.file_id)

        return msg_ids

    async def approve_order(self, order: Order, shopkeeper_id: int, context: ContextTypes.DEFAULT_TYPE):
        """Handle order approval by shopkeeper"""
        logger.info(f"Order {order.order_id} approved by shopkeeper {shopkeeper_id}.")
        order.is_accepted = True
        order.status = OrderStatus.APPROVED

        shopkeepers = BotConfig.SHOPKEEPERS.get(order.category, [])
        approving_shop = next((s for s in shopkeepers if s.id == shopkeeper_id), None)
        if approving_shop:
            order.approved_by = approving_shop.phone

        user = self.data_store.get_user(order.user_id)
        await self._remove_from_other_shopkeepers(order, shopkeeper_id, context)

        new_keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ Delivered", callback_data=f"delivered_{order.user_id}"),
            InlineKeyboardButton("🚫 Not Arrived", callback_data=f"not_arrived_{order.user_id}")
        ]])

        shop_msg_id = order.shopkeeper_msg_ids.get(str(shopkeeper_id))
        if shop_msg_id:
            try:
                await context.bot.edit_message_text(
                    chat_id=shopkeeper_id, message_id=shop_msg_id,
                    text=f"✅ *Order Approved*\n\n{MessageFormatter.format_shopkeeper_message(order, user)}",
                    parse_mode="Markdown", reply_markup=new_keyboard
                )
            except Exception:
                logger.exception(f"Error updating shopkeeper message {shop_msg_id} for order {order.order_id}.")

        sale_doc = {
            "order_id": order.order_id, "user_id": user.user_id, "shopkeeper_phone": order.approved_by,
            "category": order.category.value, "total_cost": order.total_cost, "created_at": order.created_at
        }
        self.db.sales.insert_one(sale_doc)

        logger.info(f"Created sales record for order {order.order_id}.")
        if user.strikes > 0:
            user.strikes = 0
            self.data_store.update_user(user)

        self.data_store.finalize_order(order.order_id)
        await self._log_order(order, user, "Approved", context)
        await self._notify_customer_approved(order, user, context)

    async def reject_order(self, order: Order, shopkeeper_id: int, context: ContextTypes.DEFAULT_TYPE):
        """Handle order rejection by shopkeeper"""
        logger.info(f"Order {order.order_id} rejected by shopkeeper {shopkeeper_id}.")
        order.rejections.add(str(shopkeeper_id))
        user = self.data_store.get_user(order.user_id)
        shop_msg_id = order.shopkeeper_msg_ids.get(str(shopkeeper_id))

        if shop_msg_id:
            try:
                await context.bot.edit_message_text(
                    chat_id=shopkeeper_id, message_id=shop_msg_id,
                    text=f"❌ *Order Rejected*\n\n{MessageFormatter.format_shopkeeper_message(order, user)}",
                    parse_mode="Markdown"
                )
            except Exception:
                logger.exception(f"Error updating rejection message {shop_msg_id} for order {order.order_id}.")

        total_shopkeepers = len(BotConfig.SHOPKEEPERS.get(order.category, []))
        if len(order.rejections) >= total_shopkeepers:
            logger.info(f"Order {order.order_id} rejected by all shopkeepers. Notifying customer.")
            order.status = OrderStatus.REJECTED
            await self._notify_customer_rejected(order, context)

    async def mark_delivered(self, order: Order, context: ContextTypes.DEFAULT_TYPE):
        """Mark order as delivered"""
        logger.info(f"Order {order.order_id} marked as DELIVERED.")
        order.status = OrderStatus.DELIVERED
        self.data_store.finalize_order(order.order_id)

    async def mark_not_arrived(self, order: Order, context: ContextTypes.DEFAULT_TYPE):
        """Handle customer not arriving"""
        logger.warning(f"Customer for order {order.order_id} did not arrive. User {user.user_id} strike count is now {user.strikes + 1}.")
        user = self.data_store.get_user(order.user_id)
        user.strikes += 1
        order.status = OrderStatus.NOT_ARRIVED
        self.data_store.update_user(user)

        await self._log_not_arrived(order, user, context)
        await self._notify_customer_not_arrived(order, user, context)

        if user.strikes >= 2:
            user.strikes = 0

        self.data_store.finalize_order(order.order_id)

    async def _remove_from_other_shopkeepers(self, order: Order, approved_by: int, context: ContextTypes.DEFAULT_TYPE):
        """Delete order messages from shopkeepers who didn't approve"""
        for shop_id_str, msg_id in order.shopkeeper_msg_ids.items():
            if int(shop_id_str) != approved_by:
                try:
                    await context.bot.delete_message(chat_id=int(shop_id_str), message_id=msg_id)
                except Exception:
                    logger.warning(f"Could not delete message {msg_id} for shopkeeper {shop_id_str} on order {order.order_id}.", exc_info=True)

    async def _log_order(self, order: Order, user: UserProfile, log_type: str, context: ContextTypes.DEFAULT_TYPE):
        """Log order to admin channel"""
        order_time = order.created_at.strftime("%Y-%m-%d %I:%M %p")
        receipt = MessageFormatter.format_receipt(order, user)
        log_message = (f"📋 *Order Log ({log_type})*\n\n"
                       f"👤 {user.name}\n⏰ {order_time}\n"
                       f"Approved by: {order.approved_by}\n\n{receipt}")
        logger.info(f"Logging order {order.order_id} to admin channel. Type: {log_type}.")
        await context.bot.send_message(chat_id=BotConfig.ORDER_LOG_CHANNEL_ID, text=log_message, parse_mode="Markdown")

    async def _log_not_arrived(self, order: Order, user: UserProfile, context: ContextTypes.DEFAULT_TYPE):
        """Log not arrived incident"""
        receipt = MessageFormatter.format_receipt(order, user)
        log_message = f"🚫 *LOG: Customer Did Not Arrive*\n\n👤 {user.name} (Strike {user.strikes})\n\n{receipt}"
        logger.warning(f"Logging 'Not Arrived' for order {order.order_id} to admin channel. User: {user.user_id}, Strike: {user.strikes}.")
        await context.bot.send_message(chat_id=BotConfig.ORDER_LOG_CHANNEL_ID, text=log_message, parse_mode="Markdown")

    async def _notify_customer_approved(self, order: Order, user: UserProfile, context: ContextTypes.DEFAULT_TYPE):
        """Notify customer of order approval"""
        logger.info(f"Notifying customer {user.user_id} of approval for order {order.order_id}.")
        shopkeepers = BotConfig.SHOPKEEPERS.get(order.category, [])
        post_order_msg = "• For complaints for the last order, type /complaint\n• For feedback, type /feedback\n• For a new order, type /start"

        if order.delivery_type == DeliveryType.INSTANT:
            if order.category == Category.STATIONERY:
                phones = " / ".join([s.phone for s in shopkeepers])
                message = (f"✅ Your order has been approved and will be delivered shortly!\n\n"
                           f"Shopkeeper contact: ({phones})\n\n"
                           f"Please call the shopkeeper ONLY if your order is not approved within 7 minutes from the time of order.\n\n"
                           f"Thank you for your order!\n\n{post_order_msg}")
            else:
                message = (f"✅ Your order has been approved by the shopkeeper ({order.approved_by}) and will be delivered shortly!\n\n"
                           f"Please call this number ONLY if your order is not approved within 7 minutes from the time of order.\n\n"
                           f"Thank you for your order!\n\n{post_order_msg}")
        else:  # Bulk delivery
            message = (f"✅ Your order has been approved by the shopkeeper ({order.approved_by})!\n\n"
                       f"Please call this number ONLY if your order doesn't arrive within 5 minutes of the scheduled delivery time.\n\n"
                       f"Thank you for your order!\n\n{post_order_msg}")

        await context.bot.send_message(chat_id=order.user_id, text=message)
        self.data_store.finalize_order(order.order_id)

    async def _notify_customer_rejected(self, order: Order, context: ContextTypes.DEFAULT_TYPE):
        """Notify customer of order rejection"""
        logger.info(f"Notifying customer {order.user_id} of rejection for order {order.order_id}.")
        message = ("Sorry, your last order has been rejected, maybe due to the item being out of stock.\n\n"
                   "• For complaints for the last order, type /complaint\n"
                   "• For feedback, type /feedback\n"
                   "• For a new order, type /start")
        await context.bot.send_message(chat_id=order.user_id, text=message)
        self.data_store.finalize_order(order.order_id)

    async def _notify_customer_not_arrived(self, order: Order, user: UserProfile, context: ContextTypes.DEFAULT_TYPE):
        """Notify customer about not arriving"""
        logger.info(f"Notifying customer {user.user_id} about 'Not Arrived' for order {order.order_id}. Strike count: {user.strikes}")
        post_order_msg = "• For complaints for the last order, type /complaint\n• For feedback, type /feedback\n• For a new order, type /start"
        if user.strikes == 1:
            message = (f"Hello, it seems you were not available to collect your recent order. This is your first warning. "
                       f"If this happens again, a penalty fee of ₹{BotConfig.PENALTY_FEE} will be added to your next order.\n\n{post_order_msg}")
        else:
            message = (f"Hello, you were not available to collect your order again. A penalty fee of ₹{BotConfig.PENALTY_FEE} will be added to your next order.\n\n{post_order_msg}")
        await context.bot.send_message(chat_id=order.user_id, text=message)
