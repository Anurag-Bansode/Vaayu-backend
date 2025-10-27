"""
A simple Flask API to serve catalog data to the Telegram Web App.
"""
from flask import Flask, jsonify, request
import logging
from flask_cors import CORS
from config import BotConfig
from enums import Category

logger = logging.getLogger(__name__)


def create_api():
    """Creates and configures the Flask app."""
    app = Flask(__name__)

    # Configure CORS to only allow requests from the frontend URL specified in the .env file
    frontend_url = BotConfig.WEB_APP_URL
    CORS(app, resources={r"/api/*": {"origins": frontend_url}})

    @app.before_request
    def log_request_info():
        """Log incoming request details before processing."""
        logger.info(
            f"Incoming API Request: {request.method} {request.path} from {request.remote_addr}"
        )
        logger.debug(f"Request Headers: {dict(request.headers)}")

    @app.after_request
    def log_response_info(response):
        """Log outgoing response details after processing and handle CORS headers."""
        # Log response details
        logger.info(
            f"Outgoing API Response: {request.method} {request.path} -> {response.status}"
        )
        logger.debug(f"Response Headers: {dict(response.headers)}")
        logger.debug(f"Response Body: {response.get_data(as_text=True)}")

        # Add CORS headers
        response.headers.add('Access-Control-Allow-Origin', '*')
        response.headers.add('Access-Control-Allow-Headers', 'Content-Type,Authorization')
        response.headers.add('Access-Control-Allow-Methods', 'GET,PUT,POST,DELETE,OPTIONS')

        return response

    @app.route('/api/catalog', methods=['GET'])
    def get_catalog():
        """
        Endpoint to get the entire product catalog.
        The catalog is serialized into a JSON-friendly format.
        """
        full_catalog = {}
        for category in Category:
            if category in BotConfig.CATALOGS:
                # Convert CatalogItem objects to dictionaries
                items = {
                    code: {"name": item.name, "price": item.price}
                    for code, item in BotConfig.CATALOGS[category].items()
                }
                full_catalog[category.value] = items
        return jsonify(full_catalog)

    @app.route('/api/checkout', methods=['POST'])
    def handle_checkout():
        """
        Endpoint to handle checkout data sent from the frontend.
        This data is forwarded to the Telegram bot for processing.
        """
        try:
            data = request.get_json()
            logger.info(f"Received checkout data: {data}")

            # Validate the incoming data
            if not data or 'action' not in data or 'items' not in data:
                return jsonify({"error": "Invalid data format"}), 400

            # Forward the data to the Telegram bot (mocked here)
            # In a real implementation, you would send this data to the bot via an API call
            logger.info(f"Forwarding checkout data to bot: {data}")
            return jsonify({"message": "Checkout data received and forwarded to bot"}), 200
        except Exception as e:
            logger.error(f"Error handling checkout: {e}")
            return jsonify({"error": "An error occurred while processing the checkout"}), 500

    return app