"""
E-commerce Telegram Bot - Main Application
Handles all Telegram updates and conversation flows.
"""
import logging
import json
import io
from threading import Thread
import os
import random
from datetime import datetime, time

import pandas as pd
import PyPDF2
from telegram import (Update, InlineKeyboardButton, InlineKeyboardMarkup,
                    ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove, WebAppInfo)
from telegram.ext import (ApplicationBuilder, CommandHandler, MessageHandler, filters,
                        ContextTypes, ConversationHandler, CallbackQueryHandler)

from api import create_api
from config import BotConfig
from enums import Category, DeliveryType, PrintoutColor, PrintoutSides, States, OrderStatus
from database import DataStore, db
from managers import OrderManager
from models import PrintoutDetails, UserProfile
from utils import CostCalculator, MessageFormatter, TimeValidator

logger = logging.getLogger(__name__)
class EcomBot:
    """Main bot class that handles all interactions"""

    def __init__(self, db_conn):
        """Initializes the bot, data store, and order manager."""
        self.db = db_conn
        self.data_store = DataStore(db_conn)
        self.order_manager = OrderManager(self.data_store)

    # --- Authentication Flow ---
    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle /start command"""
        rain_alert = "🌧️ *RAIN ALERT:* Deliveries are delayed!\n\n" if self.data_store.is_raining else ""
        user = self.data_store.get_user(update.effective_chat.id)

        if user and user.name:
            await update.message.reply_text(f"{rain_alert}Welcome back, {user.name}!", parse_mode="Markdown")
            user.current_order = None
            return await self._show_delivery_options(update, context)

        await update.message.reply_text(
            f"{rain_alert}Welcome! Please enter your *college email ID* (ending with {BotConfig.EMAIL_DOMAIN}):",
            parse_mode="Markdown"
        )
        return States.EMAIL

    async def handle_email(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle email input and ask for confirmation"""
        email = update.message.text.strip().lower()
        context.user_data['temp_email'] = email
        keyboard = [[
            InlineKeyboardButton("✅ Yes", callback_data="email_confirm_yes"),
            InlineKeyboardButton("🔄 Enter Again", callback_data="email_confirm_no")
        ]]
        await update.message.reply_text(
            f"You entered: `{email}`\n\nIs this correct?",
            parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return States.EMAIL_CONFIRM

    async def handle_email_confirm(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle email confirmation"""
        query = update.callback_query
        await query.answer()

        if query.data == "email_confirm_no":
            await query.edit_message_text("Please enter your college email ID again:")
            return States.EMAIL

        email = context.user_data.get('temp_email')
        if not email:
            await query.edit_message_text("Something went wrong. Please type /start again.")
            return ConversationHandler.END

        await query.edit_message_text("Processing your email...")
        return await self._process_email(email, query, context)

    async def _process_email(self, email: str, query: Update.callback_query, context: ContextTypes.DEFAULT_TYPE):
        """Helper to process email after confirmation"""
        chat_id = query.message.chat.id
        existing_user = self.data_store.get_user_by_email(email)

        if existing_user:
            context.user_data['login_user_id'] = existing_user.user_id
            keyboard = [[
                InlineKeyboardButton("🔑 Login", callback_data="login"),
                InlineKeyboardButton("📧 Use different email", callback_data="retry_email")
            ]]
            await query.message.reply_text("This email is already registered.", reply_markup=InlineKeyboardMarkup(keyboard))
            await query.edit_message_text("Please choose an option above.")
            return States.DUPLICATE_EMAIL

        if not email.endswith(BotConfig.EMAIL_DOMAIN):
            await query.edit_message_text(
                f"❌ Please use your *college email ID* (ending with {BotConfig.EMAIL_DOMAIN}).\n\nPlease enter your email again:",
                parse_mode="Markdown"
            )
            return States.EMAIL

        otp = str(random.randint(100000, 999999))
        if MessageFormatter.send_otp_email(email, otp):
            self.data_store.create_user(chat_id, email, otp)
            await query.edit_message_text(
                "✅ Email accepted! Please enter the OTP we've sent to your email address.\n\n(OTP not received? Type `send again`)"
            )
            return States.OTP

        await query.edit_message_text("❌ Sorry, there was a problem sending the OTP email. Please check the email address and try again.")
        return States.EMAIL

    async def handle_duplicate_email(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle duplicate email scenario"""
        query = update.callback_query
        await query.answer()

        if query.data == 'retry_email':
            await query.edit_message_text("Please enter a different email ID.")
            return States.EMAIL

        if query.data == 'login':
            original_user_id = context.user_data.get('login_user_id')
            if not original_user_id:
                await query.edit_message_text("Something went wrong. Please type /start again.")
                return ConversationHandler.END

            original_user = self.data_store.get_user(original_user_id)
            otp = str(random.randint(100000, 999999))
            original_user.login_otp = otp

            MessageFormatter.send_otp_email(original_user.email, otp)
            await query.edit_message_text(
                "A new OTP has been sent. Please enter it to log in.\n\n(OTP not received? Type `send again`)"
            )
            return States.LOGIN_OTP

    async def handle_login_otp(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle login OTP verification"""
        entered_otp = update.message.text.strip()
        original_user_id = context.user_data.get('login_user_id')
        original_user = self.data_store.get_user(original_user_id)

        if entered_otp.lower() == "send again":
            return await self._resend_otp(update, original_user, is_login=True)

        if original_user and entered_otp == original_user.login_otp:
            current_user_id = update.effective_chat.id
            self.data_store.users[current_user_id] = original_user
            original_user.user_id = current_user_id
            original_user.login_otp = None
            original_user.current_order = None
            await update.message.reply_text(f"✅ Login successful! Welcome back, {original_user.name}.")
            return await self._show_delivery_options(update, context)

        await update.message.reply_text("❌ Incorrect OTP. Please try again.")
        return States.LOGIN_OTP

    async def handle_otp(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle OTP verification for new users"""
        user = self.data_store.get_user(update.effective_chat.id)
        entered_text = update.message.text.strip()

        if entered_text.lower() == "send again":
            return await self._resend_otp(update, user, is_login=False)

        if user and entered_text == user.otp:
            await update.message.reply_text("✅ OTP verified! Please enter your full name.")
            return States.NAME

        await update.message.reply_text("❌ Incorrect OTP. Please try again.")
        return States.OTP

    async def _resend_otp(self, update: Update, user: UserProfile, is_login: bool):
        """Helper to resend OTP for new registration or login."""
        if not user:
            await update.message.reply_text("User data not found. Please /start again.")
            return ConversationHandler.END

        otp = str(random.randint(100000, 999999))
        if is_login:
            user.login_otp = otp
        else:
            user.otp = otp

        if MessageFormatter.send_otp_email(user.email, otp):
            await update.message.reply_text("We've sent a new OTP. Please check your email.")
        else:
            await update.message.reply_text("Sorry, there was a problem resending the OTP. Please try again in a moment.")

        return States.LOGIN_OTP if is_login else States.OTP

    async def handle_name(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle name input"""
        user = self.data_store.get_user(update.effective_chat.id)
        user.name = update.message.text.strip()
        self.data_store.update_user(user)

        contact_button = KeyboardButton("Share My Phone Number", request_contact=True)
        reply_markup = ReplyKeyboardMarkup([[contact_button]], one_time_keyboard=True, resize_keyboard=True)

        await update.message.reply_text(
            f"Thank you, {user.name}.\n\nPlease share your phone number using the button below, or type it manually.\n\n"
            f"*Note: Please ensure it is a 12-digit number starting with `91`* (e.g., `91...`).",
            reply_markup=reply_markup, parse_mode="Markdown"
        )
        return States.PHONE

    async def handle_phone_contact(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle phone number via contact share"""
        return await self._process_phone(update.message.contact.phone_number, update, context)

    async def handle_phone_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle phone number via text"""
        return await self._process_phone(update.message.text.strip(), update, context)

    async def _process_phone(self, phone_number: str, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Process and validate phone number input, then ask for confirmation"""
        phone_number = phone_number.strip().lstrip('+')
        if len(phone_number) == 10 and not phone_number.startswith("91"):
            phone_number = "91" + phone_number

        if not (phone_number.isdigit() and len(phone_number) == 12 and phone_number.startswith("91")):
            await update.message.reply_text(
                "❌ Invalid format. Please provide a 12-digit number starting with `91` (e.g., `91...`).\n\n"
                "You can also use the 'Share My Phone Number' button.",
                reply_markup=update.message.reply_markup
            )
            return States.PHONE

        context.user_data['temp_phone'] = phone_number
        keyboard = [[
            InlineKeyboardButton("✅ Yes", callback_data="phone_confirm_yes"),
            InlineKeyboardButton("🔄 Enter Again", callback_data="phone_confirm_no")
        ]]
        await update.message.reply_text(
            f"You entered: `{phone_number}`\n\nIs this correct?",
            parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return States.PHONE_CONFIRM

    async def handle_phone_confirm(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle phone confirmation"""
        query = update.callback_query
        await query.answer()

        if query.data == "phone_confirm_no":
            contact_button = KeyboardButton("Share My Phone Number", request_contact=True)
            reply_markup = ReplyKeyboardMarkup([[contact_button]], one_time_keyboard=True, resize_keyboard=True)
            await query.edit_message_text(
                "Please share your phone number again using the button, or type it manually.\n\n"
                "*Note: Please ensure it is a 12-digit number starting with `91`* (e.g., `91...`).",
                reply_markup=reply_markup, parse_mode="Markdown"
            )
            return States.PHONE

        phone_number = context.user_data.get('temp_phone')
        if not phone_number:
            await query.edit_message_text("Something went wrong. Please type /start again.")
            return ConversationHandler.END

        await query.edit_message_text("Saving phone number...")
        return await self._save_phone_and_proceed(phone_number, query, context)

    async def _save_phone_and_proceed(self, phone_number: str, query: Update.callback_query, context: ContextTypes.DEFAULT_TYPE):
        """Helper to save phone after confirmation"""
        chat_id = query.message.chat.id
        existing_user = self.data_store.get_user_by_phone(phone_number)
        if existing_user:
            await query.edit_message_text("This phone number is already linked to another account.", reply_markup=None)
            contact_button = KeyboardButton("Share My Phone Number", request_contact=True)
            reply_markup = ReplyKeyboardMarkup([[contact_button]], one_time_keyboard=True, resize_keyboard=True)
            await context.bot.send_message(
                chat_id=chat_id,
                text=("Please share a different phone number using the button below, or type it manually.\n\n"
                      "*Note: Please ensure it is a 12-digit number starting with `91`* (e.g., `91...`)."),
                reply_markup=reply_markup, parse_mode="Markdown"
            )
            return States.PHONE

        user = self.data_store.get_user(chat_id)
        user.phone = phone_number
        self.data_store.update_user(user)

        await query.edit_message_text("Phone number saved.", reply_markup=None)
        return await self._show_delivery_options(query.message, context)

    # --- Order Flow ---
    async def _show_delivery_options(self, update_or_msg, context: ContextTypes.DEFAULT_TYPE):
        """Show delivery type options"""
        if self.data_store.is_raining:
            keyboard = [[InlineKeyboardButton("🗓️ Bulk", callback_data="bulk")]]
            message_text = "Please choose your delivery type. (Instant delivery is currently unavailable due to rain)."
        else:
            keyboard = [[
                InlineKeyboardButton("🗓️ Bulk", callback_data="bulk"),
                InlineKeyboardButton("⚡ Instant (20 mins)", callback_data="instant")
            ]]
            message_text = "Please choose your delivery type:"

        reply_markup = InlineKeyboardMarkup(keyboard)
        if hasattr(update_or_msg, 'callback_query') and update_or_msg.callback_query:
            await update_or_msg.callback_query.edit_message_text(message_text, reply_markup=reply_markup)
        elif hasattr(update_or_msg, 'message'):
            await update_or_msg.message.reply_text(message_text, reply_markup=reply_markup)
        else:
            await update_or_msg.reply_text(message_text, reply_markup=reply_markup)

        return States.DELIVERY_TYPE

    async def handle_delivery_type(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle delivery type selection"""
        query = update.callback_query
        await query.answer()

        if query.data == "instant":
            if not (time(10, 30) <= datetime.now().time() <= time(21, 10)):
                keyboard = [[
                    InlineKeyboardButton("🗓️ Switch to Bulk", callback_data="bulk"),
                    InlineKeyboardButton("❌ Cancel Order", callback_data="cancel_instant")
                ]]
                await query.edit_message_text(
                    "⏰ Sorry! Instant orders are taken from *10:30 AM to 9:10 PM*.\n\nWould you like to:",
                    reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown"
                )
                return States.DELIVERY_TYPE

            context.user_data['delivery_type'] = DeliveryType.INSTANT
            return await self._show_category_options(query, context)

        if query.data == "bulk":
            context.user_data['delivery_type'] = DeliveryType.BULK
            keyboard, text = TimeValidator.get_bulk_delivery_options()
            await query.edit_message_text(text=text, reply_markup=InlineKeyboardMarkup(keyboard))
            return States.BULK_TIME

        if query.data == "cancel_instant":
            await query.edit_message_text(self._get_post_order_message())
            return ConversationHandler.END

    async def handle_bulk_time(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle bulk delivery time selection"""
        query = update.callback_query
        await query.answer()
        chosen_time_slot = next((b.text for row in query.message.reply_markup.inline_keyboard for b in row if b.callback_data == query.data), "Unknown")
        context.user_data['delivery_time'] = chosen_time_slot
        return await self._show_category_options(query, context)

    async def _show_category_options(self, query_or_update, context: ContextTypes.DEFAULT_TYPE):
        """Show category selection options"""
        rain_disclaimer = "\n\n*Please note:* Due to the rain, your delivery may be delayed." if self.data_store.is_raining else ""
        keyboard = [
            [InlineKeyboardButton("🛒 Grocery", callback_data="cat_grocery"), InlineKeyboardButton("📝 Stationery", callback_data="cat_stationery")],
            [InlineKeyboardButton("⚕️ Medical", callback_data="cat_medical"), InlineKeyboardButton("📄 Printout", callback_data="cat_printout")]
        ]
        text = f"Great! What category of items are you looking for?{rain_disclaimer}"
        reply_markup = InlineKeyboardMarkup(keyboard)

        if isinstance(query_or_update, Update):
            await query_or_update.message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")
        else:
            await query_or_update.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")
        return States.CATEGORY

    async def handle_category(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle category selection"""
        query = update.callback_query
        await query.answer()

        category = Category(query.data.split('_')[1])
        delivery_type = context.user_data.get('delivery_type')
        order = self.data_store.create_order(query.from_user.id, category, delivery_type)

        if delivery_type == DeliveryType.BULK:
            order.delivery_time = context.user_data.get('delivery_time')

        if category == Category.PRINTOUT:
            keyboard = [[InlineKeyboardButton("Color", callback_data="p_color"), InlineKeyboardButton("Black & White", callback_data="p_bw")]]
            await query.edit_message_text("Please choose the printout type:", reply_markup=InlineKeyboardMarkup(keyboard))
            return States.PRINTOUT_COLOR

        web_app_url = f"{BotConfig.WEB_APP_URL}?category={category.value}"
        keyboard = [[InlineKeyboardButton("🛒 Open Catalog", web_app=WebAppInfo(url=web_app_url))]]
        await query.edit_message_text(f"Click the button below to browse the {category.value.title()} catalog:", reply_markup=InlineKeyboardMarkup(keyboard))
        return States.ORDER

    async def handle_printout_color(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle printout color selection"""
        query = update.callback_query
        await query.answer()
        context.user_data['printout_color'] = PrintoutColor(query.data)
        keyboard = [[InlineKeyboardButton("Single Sided", callback_data="p_single"), InlineKeyboardButton("Front and Back", callback_data="p_double")]]
        await query.edit_message_text("Please choose the sidedness:", reply_markup=InlineKeyboardMarkup(keyboard))
        return States.PRINTOUT_SIDES

    async def handle_printout_sides(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle printout sides selection"""
        query = update.callback_query
        await query.answer()
        context.user_data['printout_sides'] = PrintoutSides(query.data)
        await query.edit_message_text("Please upload your PDF file now.")
        return States.PRINTOUT_UPLOAD

    async def handle_printout_upload(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle PDF upload for printout"""
        user = self.data_store.get_user(update.effective_chat.id)
        order = user.current_order
        doc = update.message.document

        if doc.mime_type != 'application/pdf':
            await update.message.reply_text("❌ Please upload a PDF file only.")
            return States.PRINTOUT_UPLOAD

        file = await context.bot.get_file(doc.file_id)
        file_path = f"{doc.file_id}.pdf"
        await file.download_to_drive(file_path)

        try:
            with open(file_path, 'rb') as f:
                page_count = len(PyPDF2.PdfReader(f).pages)
        except Exception as e:
            await update.message.reply_text(f"Sorry, I couldn't read the pages from this PDF. Error: {e}")
            return States.PRINTOUT_UPLOAD
        finally:
            if os.path.exists(file_path):
                os.remove(file_path)

        order.printout_details = PrintoutDetails(
            color=context.user_data.get('printout_color'), sides=context.user_data.get('printout_sides'),
            file_id=doc.file_id, file_name=doc.file_name, pages=page_count
        )
        order.total_cost = CostCalculator.calculate_order_cost(order, user)

        receipt_text = MessageFormatter.format_receipt(order, user)
        keyboard = [[InlineKeyboardButton("✅ Confirm Order", callback_data="confirm_final"), InlineKeyboardButton("❌ Cancel", callback_data="cancel_final")]]
        await update.message.reply_text(receipt_text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard))
        return States.CONFIRM

    async def handle_web_app_data(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle data received from the Web App (e.g., cart items)."""
        user = self.data_store.get_user(update.effective_chat.id)
        order = user.current_order

        if not order:
            await update.message.reply_text("Something went wrong. Please start a new order with /start.")
            return ConversationHandler.END

        web_app_data = update.effective_message.web_app_data.data
        try:
            parsed_data = json.loads(web_app_data)
            action = parsed_data.get('action')
            items = parsed_data.get('items', {})

            if action == "checkout":
                order.items = items
                # Proceed to finalize the cart and show confirmation
                return await self._finalize_cart(user, order, update, context)
            else:
                await update.message.reply_text("Received unknown action from Web App.")
                return States.ORDER

        except json.JSONDecodeError:
            await update.message.reply_text("Error processing Web App data. Please try again.")
            return States.ORDER

    async def handle_order(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle item selection for regular orders"""
        user = self.data_store.get_user(update.effective_chat.id)
        order = user.current_order
        text = update.message.text.strip().upper()
        catalog = BotConfig.CATALOGS.get(order.category, {})

        if text == "DONE":
            return await self._finalize_cart(user, order, update, context)

        try:
            parts = text.split()
            is_deduct = '-' in text and len(parts) == 3 and parts[1] == '-'
            if is_deduct:
                code, _, quantity_str = parts
                quantity = int(quantity_str)
                if code not in catalog:
                    await update.message.reply_text(f"❌ Unknown item code: {code}.")
                    return States.ORDER
                if quantity > order.items.get(code, 0):
                    await update.message.reply_text(f"Can't remove {quantity}, you only have {order.items.get(code, 0)}.")
                    return States.ORDER
                order.items[code] -= quantity
                if order.items[code] == 0:
                    del order.items[code]
                action_text = f"➖ Removed: {catalog[code].name} x{quantity}."
            else:
                if len(parts) != 2: raise ValueError()
                code, quantity_str = parts
                quantity = int(quantity_str)
                if code not in catalog:
                    await update.message.reply_text(f"❌ Unknown item code: {code}.")
                    return States.ORDER
                if quantity <= 0: raise ValueError()
                order.items[code] = order.items.get(code, 0) + quantity
                action_text = f"✅ Added: {catalog[code].name} x{quantity}."

            current_cart_text = MessageFormatter.format_cart(order)
            subtotal = sum(catalog[c].price * q for c, q in order.items.items())
            deduct_prompt = "\n(To remove, type `S1 - 1`)" if order.items else ""
            await update.message.reply_text(
                f"{action_text}\n\n{current_cart_text}\n*Current subtotal: ₹{subtotal}*.\n\nAdd more, type 'done', or remove items.{deduct_prompt}",
                parse_mode="Markdown"
            )
            return States.ORDER
        except (ValueError, IndexError):
            await update.message.reply_text("❌ Invalid format.\nPlease use `S1 2` to add or `S1 - 1` to remove.\n\nTo cancel this order and start again, type /start.")
            return States.ORDER

    async def _finalize_cart(self, user: UserProfile, order, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Finalize cart and show receipt"""
        if not order.items:
            await update.message.reply_text("You haven't added any items yet.\n\nTo cancel this order and start again, type /start")
            return States.ORDER

        items_subtotal = sum(BotConfig.CATALOGS[order.category][code].price * quantity for code, quantity in order.items.items())
        min_order = BotConfig.MIN_ORDER_BULK if order.delivery_type == DeliveryType.BULK else BotConfig.MIN_ORDER_INSTANT

        if items_subtotal < min_order:
            await update.message.reply_text(f"Min order for {order.delivery_type.value.lower()} is ₹{min_order}. Your subtotal is ₹{items_subtotal}. Please add more.")
            return States.ORDER

        order.total_cost = CostCalculator.calculate_order_cost(order, user)
        receipt_text = MessageFormatter.format_receipt(order, user)
        keyboard = [[InlineKeyboardButton("✅ Confirm Order", callback_data="confirm_final"), InlineKeyboardButton("❌ Cancel", callback_data="cancel_final")]]
        await update.message.reply_text(f"{receipt_text}\n\nPlease confirm your order.", parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard))
        return States.CONFIRM

    async def handle_confirmation(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle order confirmation"""
        query = update.callback_query
        await query.answer()
        user = self.data_store.get_user(query.from_user.id)
        order = user.current_order
        original_receipt = query.message.text_markdown

        if query.data == "cancel_final":
            order.status = OrderStatus.CANCELLED
            await query.edit_message_text(f"{original_receipt}\n\n---\n*Order Cancelled.*\n\n{self._get_post_order_message()}", parse_mode="Markdown")
            self.data_store.finalize_order(order.order_id)
            return ConversationHandler.END

        if not TimeValidator.is_valid_delivery_time(order.delivery_type, order.delivery_time or ""):
            order.status = OrderStatus.CANCELLED
            await query.edit_message_text(f"{original_receipt}\n\n---\n{self._get_post_order_message(is_timeout=True)}", parse_mode="Markdown")
            self.data_store.finalize_order(order.order_id)
            return ConversationHandler.END

        order.shopkeeper_msg_ids = await self.order_manager.send_to_shopkeepers(order, context)
        await query.edit_message_text(f"{original_receipt}\n\n---", parse_mode="Markdown")

        if order.delivery_type == DeliveryType.INSTANT:
            shopkeepers = BotConfig.SHOPKEEPERS.get(order.category, [])
            phones = " / ".join([s.phone for s in shopkeepers]) if order.category == Category.STATIONERY else (shopkeepers[0].phone if shopkeepers else "N/A")
            message = (f"✅ Order sent! Waiting for approval.\n\nShopkeeper contact: ({phones})\n\n"
                       f"Please call the shopkeeper ONLY if your order is not approved within 7 minutes from the time of order.")
            await context.bot.send_message(chat_id=user.user_id, text=message)
        else:
            shopkeepers = BotConfig.SHOPKEEPERS.get(order.category, [])
            phones = " / ".join(s.phone for s in shopkeepers) if order.category == Category.STATIONERY else (shopkeepers[0].phone if shopkeepers else "N/A")
            final_message = (f"✅ Order confirmed! The shopkeeper will receive it shortly.\n\nShopkeeper contact: ({phones})\n\n"
                             f"Please call the shopkeeper ONLY if your order doesn't arrive within 5 minutes of the scheduled delivery time.\n\n"
                             f"Thank you for your order!\n\n{self._get_post_order_message()}")
            await context.bot.send_message(chat_id=user.user_id, text=final_message)

        return ConversationHandler.END

    # --- Other Commands & Handlers ---
    async def browse_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Sends a button to launch the Web App"""
        user = self.data_store.get_user(update.effective_chat.id)
        if not user or not user.current_order:
            await update.message.reply_text("Please start an order first by typing /start.")
            return

        order = user.current_order
        web_app_url = f"{BotConfig.WEB_APP_URL}?category={order.category.value}"
        keyboard = [[InlineKeyboardButton("🛒 Open Catalog", web_app=WebAppInfo(url=web_app_url))]]
        await update.message.reply_text(f"Click the button below to browse the {order.category.value} catalog:", reply_markup=InlineKeyboardMarkup(keyboard))

    async def handle_shopkeeper_response(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle shopkeeper approval/rejection/delivery status"""
        query = update.callback_query
        await query.answer()
        data = query.data

        action, user_id_str = data.split('_', 1)
        user_id = int(user_id_str.split('_')[0])

        user = self.data_store.get_user(user_id)
        if not user:
            await query.edit_message_text("User not found.")
            return

        order = user.current_order if action in ['approve', 'reject'] else user.last_order
        if not order:
            await query.edit_message_text("Order not found.")
            return

        if order.is_accepted and action in ['approve', 'reject']:
            await query.answer("This order has already been processed by another shopkeeper.", show_alert=True)
            return

        shopkeeper_id = query.from_user.id
        if action == 'approve':
            await self.order_manager.approve_order(order, shopkeeper_id, context)
        elif action == 'reject':
            await self.order_manager.reject_order(order, shopkeeper_id, context)
        elif action == 'delivered':
            await self.order_manager.mark_delivered(order, context)
            await query.edit_message_text(f"✅ *Marked as Delivered*\n\n{query.message.text_markdown}", parse_mode="Markdown")
        elif action == 'not_arrived':
            await self.order_manager.mark_not_arrived(order, context)
            await query.edit_message_text(f"🚫 *Marked as 'Not Arrived'*\n\n{query.message.text_markdown}", parse_mode="Markdown")

    async def start_feedback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Start feedback conversation"""
        user = self.data_store.get_user(update.effective_chat.id)
        if not user or not user.name:
            await update.message.reply_text("Please place an order first. Type /start.")
            return ConversationHandler.END
        await update.message.reply_text("Please provide your feedback. Your feedback will help us improve our services.\nType /cancel to abort.")
        return States.FEEDBACK_TEXT

    async def handle_feedback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle feedback submission"""
        user = self.data_store.get_user(update.effective_chat.id)
        message = f"📝 *Feedback*\n\n👤 {user.name}\n📞 {user.phone}\n\n*Message:*\n{update.message.text}"
        await context.bot.send_message(chat_id=BotConfig.FEEDBACK_CHANNEL_ID, text=message, parse_mode="Markdown")
        await update.message.reply_text("Thank you for your feedback. For a new order, type /start.")
        return ConversationHandler.END

    async def start_complaint(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Start complaint conversation"""
        user = self.data_store.get_user(update.effective_chat.id)
        if not user or not user.last_order:
            await update.message.reply_text("You must have a recent completed order. Type /start.")
            return ConversationHandler.END
        await update.message.reply_text("Please type your complaint below.\nType /cancel to abort.")
        return States.COMPLAINT_TEXT

    async def handle_complaint(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle complaint submission"""
        user = self.data_store.get_user(update.effective_chat.id)
        order = user.last_order
        receipt = MessageFormatter.format_receipt(order, user)
        message = (f"🚨 *Complaint*\n\n👤 {user.name}\n📞 {user.phone}\n\nStatus: *{order.status.value}*\n\n"
                   f"🧾 *Receipt:*\n{receipt}\n\n💬 *Complaint:*\n{update.message.text}")
        complaint_doc = {
            "user_id": user.user_id, "user_name": user.name, "user_phone": user.phone, "order_id": order.order_id,
            "order_status": order.status.value, "complaint_text": update.message.text, "created_at": datetime.now()
        }
        self.db.complaints.insert_one(complaint_doc)
        await context.bot.send_message(chat_id=BotConfig.COMPLAINT_CHANNEL_ID, text=message, parse_mode="Markdown")
        await update.message.reply_text("We have received your complaint and will get back to you. For a new order, type /start.")
        return ConversationHandler.END

    async def export_data(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Exports database collections to an Excel file (admin only)."""
        if update.effective_chat.id not in BotConfig.ADMIN_IDS:
            await update.message.reply_text("You are not authorized for this action.")
            return
        await update.message.reply_text("Generating database export... ⏳")
        try:
            with io.BytesIO() as output_buffer:
                with pd.ExcelWriter(output_buffer, engine='openpyxl') as writer:
                    pd.DataFrame(list(self.db.users.find())).to_excel(writer, sheet_name='Users', index=False)
                    pd.DataFrame(list(self.db.orders.find())).to_excel(writer, sheet_name='Orders', index=False)
                    pd.DataFrame(list(self.db.complaints.find())).to_excel(writer, sheet_name='Complaints', index=False)
                    pd.DataFrame(list(self.db.sales.find())).to_excel(writer, sheet_name='Sales', index=False)
                output_buffer.seek(0)
                await context.bot.send_document(
                    chat_id=update.effective_chat.id, document=output_buffer,
                    filename=f"bot_export_{datetime.now().strftime('%Y-%m-%d_%H-%M')}.xlsx",
                    caption="Here is the database export."
                )
        except Exception:
            logger.exception("An error occurred while generating the export.")
            await update.message.reply_text(f"An error occurred while generating the export: {e}")

    async def rain_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_chat.id in BotConfig.ADMIN_IDS:
            self.data_store.is_raining = True
            await update.message.reply_text("🌧️ Rain Delay Mode ACTIVATED.")

    async def rain_stop(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_chat.id in BotConfig.ADMIN_IDS:
            self.data_store.is_raining = False
            await update.message.reply_text("✅ Rain Delay Mode DEACTIVATED.")

    async def cancel_order(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = self.data_store.get_user(update.effective_chat.id)
        if user and user.current_order:
            user.current_order = None
        await update.message.reply_text("❌ Order cancelled. Type /start to begin again.", reply_markup=ReplyKeyboardRemove())
        return ConversationHandler.END

    async def cancel_feedback_complaint(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await update.message.reply_text("Process cancelled. For a new order, type /start.")
        return ConversationHandler.END

    async def pre_start_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await update.message.reply_text("Please start by typing /start")

    def _get_post_order_message(self, is_timeout: bool = False) -> str:
        """Returns the standard message shown after an order is finished or cancelled."""
        if is_timeout:
            return "😔 Oops! You've just missed the cutoff...\nDon't worry — you can still schedule your delivery for the next available slot!\n\n• For a new order, type /start"
        return "• For complaints for the last order, type /complaint\n• For feedback, type /feedback\n• For a new order, type /start"

    def build_application(self):
        """Build and configure the application"""
        app = ApplicationBuilder().token(BotConfig.TOKEN).build()

        conv_fallbacks = [CommandHandler("cancel", self.cancel_order)]
        order_conv = ConversationHandler(
            entry_points=[CommandHandler("start", self.start)],
            states={
                States.EMAIL: [MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_email)],
                States.EMAIL_CONFIRM: [CallbackQueryHandler(self.handle_email_confirm)],
                States.DUPLICATE_EMAIL: [CallbackQueryHandler(self.handle_duplicate_email)],
                States.LOGIN_OTP: [MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_login_otp)],
                States.OTP: [MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_otp)],
                States.NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_name)],
                States.PHONE: [MessageHandler(filters.CONTACT | (filters.TEXT & ~filters.COMMAND), self.handle_phone_text)],
                States.PHONE_CONFIRM: [CallbackQueryHandler(self.handle_phone_confirm)],
                States.DELIVERY_TYPE: [CallbackQueryHandler(self.handle_delivery_type)],
                States.BULK_TIME: [CallbackQueryHandler(self.handle_bulk_time)],
                States.CATEGORY: [CallbackQueryHandler(self.handle_category)],
                States.ORDER: [
                    MessageHandler(filters.StatusUpdate.WEB_APP_DATA, self.handle_web_app_data), # Handle Web App data first
                    MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_order) # Then handle manual text input
                ],
                States.PRINTOUT_COLOR: [CallbackQueryHandler(self.handle_printout_color)],
                States.PRINTOUT_SIDES: [CallbackQueryHandler(self.handle_printout_sides)],
                States.PRINTOUT_UPLOAD: [MessageHandler(filters.Document.PDF, self.handle_printout_upload)],
                States.CONFIRM: [CallbackQueryHandler(self.handle_confirmation)],
            },
            fallbacks=conv_fallbacks, allow_reentry=True
        )

        feedback_conv = ConversationHandler(
            entry_points=[CommandHandler("feedback", self.start_feedback)],
            states={States.FEEDBACK_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_feedback)]},
            fallbacks=[CommandHandler("cancel", self.cancel_feedback_complaint)]
        )

        complaint_conv = ConversationHandler(
            entry_points=[CommandHandler("complaint", self.start_complaint)],
            states={States.COMPLAINT_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_complaint)]},
            fallbacks=[CommandHandler("cancel", self.cancel_feedback_complaint)]
        )

        app.add_handler(CommandHandler("browse", self.browse_command))
        app.add_handler(order_conv)
        app.add_handler(feedback_conv)
        app.add_handler(complaint_conv)
        app.add_handler(CallbackQueryHandler(self.handle_shopkeeper_response, pattern=r"^(approve|reject|delivered|not_arrived)_.+"))
        app.add_handler(CommandHandler("rain_start", self.rain_start))
        app.add_handler(CommandHandler("rain_stop", self.rain_stop))
        app.add_handler(CommandHandler("export", self.export_data))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.pre_start_handler))

        return app


def main():
    """Main entry point"""
    try:
        logger.info("🚀 Starting Flask API server on a background thread...")
        api = create_api()
        api_thread = Thread(target=lambda: api.run(host='0.0.0.0', port=5001), daemon=True)
        api_thread.start()
        logger.info("✅ Flask API is running.")
        db.client.server_info()
        logger.info("✅ Connected to MongoDB.")
    except Exception:
        logger.exception("❌ Could not connect to MongoDB.")
        return

    logger.info("🔧 Setting up database indexes...")
    try:
        db.users.create_index("user_id", unique=True)
        db.orders.create_index("created_at", expireAfterSeconds=1209600)
        db.complaints.create_index("created_at", expireAfterSeconds=1209600)
        db.sales.create_index("created_at", expireAfterSeconds=5184000)
        logger.info("✅ Database indexes are set.")
    except Exception:
        logger.warning("⚠️  Warning: Could not set all DB indexes.", exc_info=True)

    logger.info("🤖 Initializing E-commerce Bot...")
    bot = EcomBot(db)
    app = bot.build_application()

    logger.info("✅ Bot is running... Press Ctrl + C to stop.")
    app.run_polling()


if __name__ == "__main__":
    main()
