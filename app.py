from cookbooks import COOKBOOKS
import os
import re
import json
import base64
import csv
import io
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from datetime import timedelta
from pathlib import Path
from collections import Counter
from contextlib import contextmanager
from functools import wraps
from threading import Lock, Thread
from urllib.parse import urlencode, quote, urlsplit, urlunsplit, parse_qsl
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError
from werkzeug.utils import secure_filename
import mimetypes
import hmac
import requests
import secrets
import smtplib
import ssl
from email.message import EmailMessage


from dotenv import load_dotenv
from flask import (
    Flask,
    render_template,
    render_template_string,
    request,
    redirect,
    url_for,
    flash,
    session,
    abort,
    jsonify,
    Response,
    g,
    has_request_context,
)
from markupsafe import Markup
import markdown as md
import jsm_analytics as analytics
from marketing.google_ads import data_manager


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

BLOG_DIR = BASE_DIR / "blogs"
DEFAULT_SIGNED_BOOK_PAYMENT_LINK = "https://www.paypal.com/ncp/payment/SLQDNTABMS9JS"
THROUGH_THE_LENS_SERIES = "A Coruña Through the Lens"

app = Flask(__name__)
app.url_map.strict_slashes = False
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-change-me")
app.config["COOKBOOK_PUBLIC_CHECKOUT_ENABLED"] = os.getenv("COOKBOOK_PUBLIC_CHECKOUT_ENABLED", "") == "1"
# Cookbook checkout is sandbox-only and disabled unless explicitly configured.
for key in ("COOKBOOK_PREORDER_MODE", "COOKBOOK_PREORDER_DATABASE_URL", "COOKBOOK_SANDBOX_PAYPAL_CLIENT_ID", "COOKBOOK_SANDBOX_PAYPAL_SECRET", "COOKBOOK_SANDBOX_PAYPAL_WEBHOOK_ID", "COOKBOOK_US_SHIPPING_CENTS", "COOKBOOK_CA_SHIPPING_CENTS", "COOKBOOK_CA_ADDITIONAL_CENTS", "COOKBOOK_SHIPPING_WINDOW"):
    app.config[key] = os.getenv(key, "")
app.config["COOKBOOK_SHIPPING_WINDOW"] = os.getenv("COOKBOOK_SHIPPING_WINDOW", "January 19–31, 2027")
app.config["COOKBOOK_US_SHIPPING_CENTS"] = os.getenv("COOKBOOK_US_SHIPPING_CENTS", "795")
from public_checkout_proxy import bp as public_checkout_blueprint
app.register_blueprint(public_checkout_blueprint)
from cookbook_preorders import bp as cookbook_preorders_blueprint
app.register_blueprint(cookbook_preorders_blueprint)

app.config["SITE_NAME"] = os.getenv("SITE_NAME", "JSM Cooperative Corporation")
app.config["SITE_DOMAIN"] = os.getenv("SITE_DOMAIN", "https://jsmcoop.com")
app.config["CONTACT_EMAIL"] = os.getenv("CONTACT_EMAIL", "books@jsmcoop.com")
app.config["PAYPAL_DONATE_BUTTON_ID"] = os.getenv("PAYPAL_DONATE_BUTTON_ID", "TLWCSL2KJDZQU")
app.config["GA_MEASUREMENT_ID"] = os.getenv("GA_MEASUREMENT_ID", "").strip()
app.config["PAYPAL_SIGNED_BOOK_URL"] = os.getenv("PAYPAL_SIGNED_BOOK_URL", DEFAULT_SIGNED_BOOK_PAYMENT_LINK).strip()
app.config["PAYPAL_API_BASE_URL"] = os.getenv("PAYPAL_API_BASE_URL", "https://api-m.paypal.com").rstrip("/")
app.config["PAYPAL_CLIENT_ID"] = os.getenv("PAYPAL_CLIENT_ID", "").strip()
app.config["PAYPAL_CLIENT_SECRET"] = os.getenv("PAYPAL_CLIENT_SECRET", "").strip()
app.config["PAYPAL_WEBHOOK_ID"] = os.getenv("PAYPAL_WEBHOOK_ID", "").strip()
app.config["BOOK_DIRECT_CHECKOUT_URL"] = os.getenv(
    "BOOK_DIRECT_CHECKOUT_URL",
    app.config["PAYPAL_SIGNED_BOOK_URL"],
).strip()
app.config["BOOK_DIRECT_PROVIDER"] = os.getenv("BOOK_DIRECT_PROVIDER", "PayPal").strip()
app.config["BOOK_DIRECT_PRICE_AMOUNT"] = os.getenv("BOOK_DIRECT_PRICE_AMOUNT", "15.00").strip()
app.config["BOOK_DIRECT_PRICE_CURRENCY"] = os.getenv("BOOK_DIRECT_PRICE_CURRENCY", "USD").strip().upper()
app.config["BLOG_IMAGE_UPLOAD_DIR"] = BASE_DIR / "static" / "images" / "blog"
app.config["BLOG_VIDEO_UPLOAD_DIR"] = BASE_DIR / "static" / "videos" / "blog"
app.config["PAYPAL_WEBHOOK_EVENT_LOG"] = Path(
    os.getenv("PAYPAL_WEBHOOK_EVENT_LOG", BASE_DIR / "data" / "paypal_webhook_events.jsonl")
)
app.config["PAYPAL_VERIFIED_PURCHASE_LOG"] = Path(
    os.getenv("PAYPAL_VERIFIED_PURCHASE_LOG", BASE_DIR / "data" / "paypal_verified_purchases.jsonl")
)
app.config["BOOK_DIRECT_CHECKOUT_ATTRIBUTION_LOG"] = Path(
    os.getenv("BOOK_DIRECT_CHECKOUT_ATTRIBUTION_LOG", BASE_DIR / "data" / "book_checkout_attribution.jsonl")
)
app.config["GOOGLE_ADS_OFFLINE_CONVERSION_LOG"] = Path(
    os.getenv("GOOGLE_ADS_OFFLINE_CONVERSION_LOG", BASE_DIR / "data" / "google_ads_offline_conversions.jsonl")
)
app.config["GOOGLE_ADS_CUSTOMER_ID"] = re.sub(r"\D", "", os.getenv("GOOGLE_ADS_CUSTOMER_ID", ""))
app.config["GOOGLE_ADS_PAYPAL_CHECKOUT_STARTED_CONVERSION_ACTION_ID"] = os.getenv(
    "GOOGLE_ADS_PAYPAL_CHECKOUT_STARTED_CONVERSION_ACTION_ID", ""
).strip()
app.config["GOOGLE_ADS_PAYPAL_CHECKOUT_STARTED_CONVERSION_ACTION_RESOURCE"] = os.getenv(
    "GOOGLE_ADS_PAYPAL_CHECKOUT_STARTED_CONVERSION_ACTION_RESOURCE", ""
).strip()
app.config["GOOGLE_ADS_PAYPAL_PURCHASE_CONVERSION_ACTION_ID"] = os.getenv(
    "GOOGLE_ADS_PAYPAL_PURCHASE_CONVERSION_ACTION_ID", ""
).strip()
app.config["GOOGLE_ADS_PAYPAL_PURCHASE_CONVERSION_ACTION_RESOURCE"] = os.getenv(
    "GOOGLE_ADS_PAYPAL_PURCHASE_CONVERSION_ACTION_RESOURCE", ""
).strip()
app.config["GOOGLE_ADS_SIGNED_BOOK_PURCHASE_CONVERSION_ACTION_ID"] = os.getenv(
    "GOOGLE_ADS_SIGNED_BOOK_PURCHASE_CONVERSION_ACTION_ID", ""
).strip()
app.config["GOOGLE_DATA_MANAGER_VALIDATE_ONLY"] = os.getenv(
    "GOOGLE_DATA_MANAGER_VALIDATE_ONLY", ""
).strip()
app.config["GOOGLE_DATA_MANAGER_QUOTA_PROJECT"] = os.getenv(
    "GOOGLE_DATA_MANAGER_QUOTA_PROJECT", "jsmcoop-ads-api-305-2026"
).strip()
app.config["GOOGLE_ADS_LEGACY_PURCHASE_UPLOAD_ENABLED"] = os.getenv(
    "GOOGLE_ADS_LEGACY_PURCHASE_UPLOAD_ENABLED", "0"
).lower() in {"1", "true", "yes", "on"}
app.config["ANALYTICS_DB_PATH"] = Path(os.getenv("ANALYTICS_DB_PATH", BASE_DIR / "data" / "jsm_analytics.sqlite3"))
app.config["ANALYTICS_ENABLED"] = os.getenv("ANALYTICS_ENABLED", "1")
app.config["ANALYTICS_ENVIRONMENT"] = os.getenv("ANALYTICS_ENVIRONMENT", os.getenv("FLASK_ENV", "production"))
app.config["ANALYTICS_STORAGE_BACKEND"] = os.getenv("ANALYTICS_STORAGE_BACKEND", "local")
app.config["ANALYTICS_REMOTE_BASE_URL"] = os.getenv("ANALYTICS_REMOTE_BASE_URL", "")
app.config["ANALYTICS_REMOTE_API_TOKEN"] = os.getenv("ANALYTICS_REMOTE_API_TOKEN", "")
app.config["ANALYTICS_REMOTE_TIMEOUT_SECONDS"] = os.getenv("ANALYTICS_REMOTE_TIMEOUT_SECONDS", "10")
app.config["ADMIN_VISITS_DB_PATH"] = Path(os.getenv("ADMIN_VISITS_DB_PATH", BASE_DIR / "data" / "admin_dashboard_visits.sqlite3"))
app.config["ADMIN_DASHBOARD_CACHE_SECONDS"] = int(os.getenv("ADMIN_DASHBOARD_CACHE_SECONDS", "300") or 300)
app.config["GOOGLE_ADS_REPORT_CACHE_SECONDS"] = int(os.getenv("GOOGLE_ADS_REPORT_CACHE_SECONDS", "900") or 900)
app.config["SEARCH_CONSOLE_REPORT_CACHE_SECONDS"] = int(os.getenv("SEARCH_CONSOLE_REPORT_CACHE_SECONDS", "900") or 900)
app.config["GOOGLE_SEARCH_CONSOLE_SITE_URL"] = os.getenv("GOOGLE_SEARCH_CONSOLE_SITE_URL", "").strip()
app.config["GOOGLE_SEARCH_CONSOLE_CREDENTIALS_JSON"] = os.getenv("GOOGLE_SEARCH_CONSOLE_CREDENTIALS_JSON", "").strip()
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.getenv("SESSION_COOKIE_SECURE", "0").lower() in {"1", "true", "yes"}

app.config["BLOG_IMAGE_URL_PREFIX"] = "images/blog"
app.config["BLOG_VIDEO_URL_PREFIX"] = "videos/blog"

app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024  # 200 MB upload limit

ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp", "svg"}
ALLOWED_VIDEO_EXTENSIONS = {"mp4", "webm", "mov", "m4v"}
EXTERNAL_REPORT_REFRESH_LOCK = Lock()
DASHBOARD_CACHE_REFRESH_LOCK = Lock()


# Use the exact Mailchimp POST action URL from your embedded form.
# Example:
# https://jsmcoop.us22.list-manage.com/subscribe/post?u=...&id=...&f_id=...
app.config["MAILCHIMP_ACTION_URL"] = os.getenv("MAILCHIMP_ACTION_URL", "").replace("&amp;", "&")
app.config["MAILCHIMP_HONEYPOT_NAME"] = os.getenv("MAILCHIMP_HONEYPOT_NAME", "")

app.config["YOUTUBE_URL"] = os.getenv("YOUTUBE_URL", "https://www.youtube.com/@JSm.cooperative")
app.config["TIKTOK_URL"] = os.getenv("TIKTOK_URL", "https://www.tiktok.com/@jsm.cooperative")
app.config["INSTAGRAM_URL"] = os.getenv("INSTAGRAM_URL", "https://www.instagram.com/jsm.cooperative/")


NAV_ITEMS = [
    ("Home", "home"),
    ("Signed Book", "book_signed"),
    ("Cookbooks", "cookbook_catalog"),
    ("Newsletter", "newsletter_page"),
    ("Blogs", "blogs"),
    ("Our Team", "team"),
    ("Chapter Readings", "chapter_readings"),
    ("Donate", "donate"),
    ("Contact", "contact"),
]

BOOK_PRODUCT = {
    "title": "The Man in the Ball Cap",
    "subtitle": "A mystery set in A Coruña, Spain",
    "genre": "Literary mystery",
    "setting": "A Coruña, Spain",
    "author": "JSM Cooperative",
    "description": (
        "A dark mystery set in A Coruña, Spain, where private investigator Pepe Miguel follows "
        "a dangerous case through secrets, occult rituals, and rising danger."
    ),
    "cover": "images/BOOK3D.png",
    "cover_webp": "images/BOOK3D.webp",
    "preview_asin": "B0CPKTVMYX",
    "preview_url": (
        "https://read.amazon.com/kp/card?asin=B0CPKTVMYX&preview=inline&linkCode=kpe&"
        "ref_=cm_sw_r_kb_dp_6ZFC66VA6C4D8CH1W11N"
    ),
}

BOOK_RETAILERS = [
    {
        "key": "barnes_noble",
        "label": "Barnes & Noble",
        "edition": "Paperback edition",
        "retailer": "barnes_noble",
        "book_language": "en",
        "event": "retailer_click_barnes_noble",
        "url": "https://www.barnesandnoble.com/w/the-man-in-the-ballcap-jsm-cooperative/1144453545?ean=9798822929067",
    },
    {
        "key": "amazon_us",
        "label": "Amazon US",
        "edition": "Kindle / English edition",
        "retailer": "amazon_us",
        "book_language": "en",
        "event": "retailer_click_amazon_us",
        "url": "https://www.amazon.com/Man-Ballcap-JSM-Cooperative-ebook/dp/B0CPKTVMYX",
    },
    {
        "key": "amazon_es",
        "label": "Amazon Spain",
        "edition": "Spanish edition",
        "retailer": "amazon_es",
        "book_language": "es",
        "event": "retailer_click_amazon_es",
        "url": "https://www.amazon.es/dp/B0D2MB8JWZ?_encoding=UTF8&psc=1&ref=cm_sw_r_cp_ud_dp_S0G3AYNGCN99JYH66EG9_1&ref_=cm_sw_r_cp_ud_dp_S0G3AYNGCN99JYH66EG9_1&social_share=cm_sw_r_cp_ud_dp_S0G3AYNGCN99JYH66EG9_1",
    },
]

SIGNED_BOOK_IMAGES = {
    "mockup": {
        "src": "images/book-signed/the-man-in-the-ballcap-3d-book-mockup.jpg",
        "webp": "images/book-signed/the-man-in-the-ballcap-3d-book-mockup.webp",
        "alt": "3D mockup of The Man in the Ball Cap signed direct edition",
        "width": 1500,
        "height": 1150,
    },
    "front_cover": {
        "src": "images/book-signed/the-man-in-the-ballcap-front-cover.jpg",
        "webp": "images/book-signed/the-man-in-the-ballcap-front-cover.webp",
        "alt": "Front cover of The Man in the Ball Cap",
        "width": 907,
        "height": 1360,
    },
    "back_cover": {
        "src": "images/book-signed/the-man-in-the-ballcap-back-cover.jpg",
        "webp": "images/book-signed/the-man-in-the-ballcap-back-cover.webp",
        "alt": "Back cover of The Man in the Ball Cap",
        "width": 907,
        "height": 1360,
    },
    "signed_clean": {
        "src": "images/book-signed/the-man-in-the-ballcap-signed-title-page-clean.jpg",
        "webp": "images/book-signed/the-man-in-the-ballcap-signed-title-page-clean.webp",
        "alt": "Signed title page with #JoinTheCamino inscription",
        "width": 1152,
        "height": 1536,
    },
    "signed_author": {
        "src": "images/book-signed/the-man-in-the-ballcap-signed-copy-author-photo.jpg",
        "webp": "images/book-signed/the-man-in-the-ballcap-signed-copy-author-photo.webp",
        "alt": "JSM Cooperative author holding a signed copy of The Man in the Ball Cap",
        "width": 1152,
        "height": 1536,
    },
    "signed_handheld": {
        "src": "images/book-signed/the-man-in-the-ballcap-signed-title-page-handheld.jpg",
        "webp": "images/book-signed/the-man-in-the-ballcap-signed-title-page-handheld.webp",
        "alt": "Handheld signed title page of The Man in the Ball Cap",
        "width": 1152,
        "height": 1536,
    },
}

PAGE_META = {
    "home": {
        "title": "JSM Cooperative Corporation",
        "description": "JSM Cooperative publishes stories, supports mission-aligned nonprofit impact, and invites readers to join creative campaigns that give back.",
    },
    "about": {
        "title": "About JSM Cooperative",
        "description": "Learn how JSM Cooperative uses storytelling, publishing, and community support to advance nonprofit-aligned impact.",
    },
    "book": {
        "title": "The Man in the Ball Cap | Mystery Set in A Coruña, Spain",
        "description": "Read or buy The Man in the Ball Cap, a dark mystery set in A Coruña, Spain, with secrets, occult rituals, and a dangerous case.",
        "image": "images/BOOK3D.png",
    },
    "book_signed": {
        "title": "Signed Copy of The Man in the Ball Cap | Direct From JSM",
        "description": "Order a personally signed physical paperback of The Man in the Ball Cap direct from JSM Cooperative for $15 plus shipping.",
        "image": SIGNED_BOOK_IMAGES["mockup"]["src"],
    },
    "checkout_success": {
        "title": "Thank You for Supporting JSM Cooperative",
        "description": "Thank you for returning from PayPal after ordering The Man in the Ball Cap signed copy.",
        "image": SIGNED_BOOK_IMAGES["signed_clean"]["src"],
    },
    "checkout_cancel": {
        "title": "Checkout Was Not Completed",
        "description": "Return to the signed-copy page, try PayPal checkout again, or read a free preview of The Man in the Ball Cap.",
        "image": SIGNED_BOOK_IMAGES["mockup"]["src"],
    },
    "pillar_article": {
        "title": "Mystery, Memory & Galicia | The World Behind The Man in the Ball Cap",
        "description": "Explore Galicia, A Coruña, mystery fiction, memory, atmosphere, and the world behind The Man in the Ball Cap.",
        "image": SIGNED_BOOK_IMAGES["front_cover"]["src"],
    },
    "blogs": {
        "title": "JSM Cooperative Blog",
        "description": "Read updates from JSM Cooperative about books, nonprofit impact, publishing, and the Camino campaign.",
    },
    "a_coruna_things_to_do": {
        "title": "Things to Do in A Coruña, Spain | JSM Cooperative Corporation",
        "description": "Discover things to do in A Coruña, Galicia, from the Tower of Hercules and Atlantic promenade to beaches, viewpoints, historic streets and stories from the city.",
        "image": "images/Landscape_1.png",
    },
    "a_coruna_literary_walking_tour": {
        "title": "A Coruña Literary Walking Tour | JSM Cooperative Corporation",
        "description": "Explore A Coruña through its streets, coastline, history and stories on a literary walking route inspired by the city and the world behind The Man in the Ball Cap.",
        "image": "images/Landscape_1.png",
    },
    "a_coruna_through_the_lens": {
        "title": "A Coruña Through the Lens | JSM Cooperative Corporation",
        "description": "Explore A Coruña Through the Lens, a collection of photography, places, neighborhoods, coastlines and stories from JSM Cooperative's A Coruña archive.",
        "image": "images/Landscape_1.png",
    },
    "projects": {
        "title": "Community Projects",
        "description": "Explore JSM Cooperative projects connecting creative publishing, education, health, empathy, and community support.",
    },
    "donate": {
        "title": "Donate to JSM Cooperative",
        "description": "Support JSM Cooperative's storytelling, publishing, and nonprofit-aligned work through a secure donation path.",
    },
    "team": {
        "title": "Our Team",
        "description": "Meet the JSM Cooperative team behind the publishing, creative campaigns, and mission-aligned nonprofit work.",
    },
    "chapter_readings": {
        "title": "Chapter Readings",
        "description": "Listen to and explore chapter readings and story updates from The Man in the Ball Cap.",
    },
    "novel_subscription": {
        "title": "Join The Camino Novel Subscription",
        "description": "Join JSM Cooperative's monthly novel subscription campaign supporting books, readers, and nonprofit-aligned impact.",
    },
    "newsletter_page": {
        "title": "JSM Cooperative Newsletter",
        "description": "Join The Camino newsletter for updates on books, blogs, community campaigns, and nonprofit impact.",
    },
    "contact": {
        "title": "Contact JSM Cooperative",
        "description": "Contact JSM Cooperative about books, publishing, donations, partnerships, and community campaigns.",
    },
    "privacy": {
        "title": "Privacy Policy",
        "description": "Read the JSM Cooperative privacy policy for website, newsletter, and contact form information.",
    },
    "terms": {
        "title": "Terms and Disclaimer",
        "description": "Read JSM Cooperative terms, disclaimers, and website use information.",
    },
    "instagram": {
        "title": "JSM Cooperative on Instagram",
        "description": "Find JSM Cooperative's Instagram profile for book updates, creative campaigns, and community impact.",
    },
    "tiktok": {
        "title": "JSM Cooperative on TikTok",
        "description": "Find JSM Cooperative's TikTok profile for book updates, creative campaigns, and community impact.",
    },
    "youtube": {
        "title": "JSM Cooperative on YouTube",
        "description": "Find JSM Cooperative's YouTube channel for chapter readings, videos, and creative campaign updates.",
    },
}

LANDING_PAGES = {
    "mystery_book_spain": {
        "path": "/mystery-book-spain",
        "lang": "en",
        "eyebrow": "Literary Mystery Set In Spain",
        "headline": "A dark mystery set on the Galician coast.",
        "lede": "Private investigator Pepe Miguel follows a dangerous case through A Coruña, where occult rituals, buried secrets, and rising danger point toward a killer who may strike again.",
        "primary_label": "Order the Signed Edition",
        "secondary_label": "Read Free Preview",
        "signed_primary": True,
        "impact": "Your purchase also supports JSM Cooperative's mission-aligned nonprofit work.",
        "story_heading": "Follow the clues through A Coruña.",
        "story_intro": "This page is for readers who want an atmospheric mystery with a real sense of place. The case begins with Pepe Miguel and grows darker as secrets, symbols, and danger gather around the investigation.",
        "audience": [
            "Atmospheric mystery readers",
            "Readers drawn to books set in Spain and Galicia",
            "Readers who like clue-driven suspense with a darker edge",
        ],
        "meta": {
            "title": "Mystery Book Set in Spain | The Man in the Ball Cap",
            "description": "Discover The Man in the Ball Cap, a literary mystery set in A Coruña, Spain, with a free preview and purchase options.",
        },
    },
    "book_that_gives_back": {
        "path": "/book-that-gives-back",
        "lang": "en",
        "eyebrow": "A Novel With Impact",
        "headline": "A signed mystery novel whose purchase supports nonprofit work.",
        "lede": "Order a signed copy of The Man in the Ball Cap and read a dark A Coruña mystery while helping JSM Cooperative fund mission-aligned impact.",
        "primary_label": "Buy Directly from JSM",
        "secondary_label": "Read the Preview",
        "signed_primary": True,
        "impact": "100% of novel profits donated.",
        "story_heading": "A book gift with a story behind it.",
        "story_intro": "The signed direct edition gives readers a physical paperback, a personal inscription, and a clear connection to the cooperative's work.",
        "audience": [
            "Mission-driven gift buyers",
            "Readers who want a suspense novel with a concrete giving connection",
            "Supporters of books, storytelling, and nonprofit impact",
        ],
        "meta": {
            "title": "Book That Gives Back | The Man in the Ball Cap",
            "description": "Buy The Man in the Ball Cap and support JSM Cooperative's mission-aligned nonprofit work through impact-centered publishing.",
        },
    },
    "free_book_preview": {
        "path": "/free-book-preview",
        "lang": "en",
        "eyebrow": "Free Kindle Preview",
        "headline": "Read the opening before deciding.",
        "lede": "Sample The Man in the Ball Cap in your browser and see whether Pepe Miguel's A Coruña case pulls you in.",
        "primary_label": "Start Free Preview",
        "secondary_label": "Order the Signed Copy",
        "signed_after_preview": True,
        "impact": "If the preview pulls you into the story, you can choose the retailer edition or order a signed copy directly from JSM.",
        "story_heading": "Start with the first pages.",
        "story_intro": "No pressure, no guesswork. Read a sample, get a feel for the mystery, and choose your edition only if the case has you turning pages.",
        "preview_first": True,
        "audience": [
            "Readers who want to sample before buying",
            "Mystery fans comparing their next read",
            "Gift buyers checking the tone before ordering",
        ],
        "meta": {
            "title": "Free Book Preview | The Man in the Ball Cap",
            "description": "Read a free Kindle preview of The Man in the Ball Cap, then choose your preferred purchase option.",
        },
    },
    "spanish_ballcap": {
        "path": "/es/el-hombre-de-la-gorra",
        "lang": "es",
        "eyebrow": "Misterio Literario En A Coruña",
        "headline": "Un misterio en A Coruña donde la memoria deja señales.",
        "lede": "El Hombre de la Gorra invita al lector a entrar en una historia de símbolos, sombras y recuerdos en la costa gallega.",
        "primary_label": "Comprar edición española",
        "secondary_label": "Leer muestra gratis",
        "impact": "Tu compra también apoya la misión de JSM Cooperative y su trabajo creativo con impacto social.",
        "audience_heading": "Para lectores que buscan",
        "audience": [
            "Misterios atmosféricos con sentido literario",
            "Historias ambientadas en España y Galicia",
            "Novelas donde el lugar, la memoria y los símbolos importan",
        ],
        "meta": {
            "title": "El Hombre de la Gorra | Misterio literario en A Coruña",
            "description": "Compra o lee una muestra de El Hombre de la Gorra, la edición en español de The Man in the Ball Cap.",
        },
        "primary_retailer": "amazon_es",
    },
}





def get_file_extension(filename):
    if "." not in filename:
        return ""

    return filename.rsplit(".", 1)[1].lower().strip()


def make_unique_path(directory, filename):
    directory.mkdir(parents=True, exist_ok=True)

    candidate = directory / filename

    if not candidate.exists():
        return candidate

    stem = candidate.stem
    suffix = candidate.suffix
    timestamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")

    return directory / f"{stem}-{timestamp}{suffix}"


def build_safe_upload_filename(original_filename, requested_filename=""):
    original_filename = secure_filename(original_filename or "")
    requested_filename = secure_filename(requested_filename or "")

    original_ext = get_file_extension(original_filename)

    if not original_filename or not original_ext:
        return None, None

    if requested_filename:
        requested_ext = get_file_extension(requested_filename)

        if requested_ext:
            safe_filename = requested_filename
        else:
            safe_filename = f"{requested_filename}.{original_ext}"
    else:
        timestamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")
        original_stem = Path(original_filename).stem
        safe_filename = f"{original_stem}-{timestamp}.{original_ext}"

    return safe_filename, original_ext


def absolute_url(path):
    if path.startswith("http://") or path.startswith("https://"):
        return path

    root = app.config["SITE_DOMAIN"].rstrip("/")
    if not path.startswith("/"):
        path = f"/{path}"

    return f"{root}{path}"


def static_absolute_url(filename):
    return absolute_url(url_for("static", filename=filename))


def get_organization_schema():
    return {
        "@context": "https://schema.org",
        "@type": "Organization",
        "name": app.config["SITE_NAME"],
        "url": app.config["SITE_DOMAIN"].rstrip("/"),
        "logo": static_absolute_url("images/Logo.png"),
        "email": app.config["CONTACT_EMAIL"],
        "sameAs": [
            app.config["YOUTUBE_URL"],
            app.config["TIKTOK_URL"],
            app.config["INSTAGRAM_URL"],
        ],
    }


def get_book_schema():
    return {
        "@context": "https://schema.org",
        "@type": "Book",
        "name": BOOK_PRODUCT["title"],
        "author": {
            "@type": "Organization",
            "name": BOOK_PRODUCT["author"],
        },
        "genre": BOOK_PRODUCT["genre"],
        "description": BOOK_PRODUCT["description"],
        "image": static_absolute_url(BOOK_PRODUCT["cover"]),
        "inLanguage": ["en", "es"],
        "offers": [
            {
                "@type": "Offer",
                "url": retailer["url"],
                "availability": "https://schema.org/InStock",
                "seller": {
                    "@type": "Organization",
                    "name": retailer["label"],
                },
            }
            for retailer in BOOK_RETAILERS
        ],
    }


def get_signed_book_offer_schema():
    return {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Signed Copy of The Man in the Ball Cap",
        "description": "A personally signed physical paperback ordered directly from JSM Cooperative.",
        "image": static_absolute_url(SIGNED_BOOK_IMAGES["mockup"]["src"]),
        "brand": {
            "@type": "Organization",
            "name": app.config["SITE_NAME"],
        },
        "offers": {
            "@type": "Offer",
            "url": absolute_url("/book/signed"),
            "price": app.config["BOOK_DIRECT_PRICE_AMOUNT"],
            "priceCurrency": app.config["BOOK_DIRECT_PRICE_CURRENCY"],
            "availability": "https://schema.org/InStock",
            "seller": {
                "@type": "Organization",
                "name": app.config["SITE_NAME"],
            },
        },
    }


def get_article_schema(post, canonical_path):
    return {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": post["title"],
        "description": post.get("meta_description") or post["excerpt"],
        "author": {
            "@type": "Organization",
            "name": post["author"],
        },
        "publisher": {
            "@type": "Organization",
            "name": app.config["SITE_NAME"],
            "logo": {
                "@type": "ImageObject",
                "url": static_absolute_url("images/Logo.png"),
            },
        },
        "datePublished": post["date"],
        "mainEntityOfPage": absolute_url(canonical_path),
        "image": absolute_url(post["cover"]) if post["cover"].startswith("/") else static_absolute_url(post["cover"]),
    }


def get_breadcrumb_schema(items):
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": index + 1,
                "name": item["name"],
                "item": absolute_url(item["url"]),
            }
            for index, item in enumerate(items)
        ],
    }


def get_webpage_schema(title, description, path):
    return {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "name": title,
        "description": description,
        "url": absolute_url(path),
        "isPartOf": {
            "@type": "WebSite",
            "name": app.config["SITE_NAME"],
            "url": app.config["SITE_DOMAIN"].rstrip("/"),
        },
    }


def build_page_meta(endpoint, path=None, overrides=None):
    base = PAGE_META.get(endpoint, {}).copy()
    overrides = overrides or {}
    base.update(overrides)

    if path is None:
        path = request.path

    base.setdefault("title", app.config["SITE_NAME"])
    base.setdefault("description", "Stories that fund a better world through publishing and nonprofit-aligned impact.")
    base.setdefault("canonical_url", absolute_url(path))
    base.setdefault("og_title", base["title"])
    base.setdefault("og_description", base["description"])

    image = base.get("image") or "images/Logo.png"
    base.setdefault("og_image", static_absolute_url(image))

    return base


def render_public_template(template_name, endpoint, **context):
    meta_overrides = context.pop("meta", None)
    context["page_meta"] = build_page_meta(endpoint, overrides=meta_overrides)
    return render_template(template_name, **context)


def campaign_module_html(kind):
    modules = {
        "discover": {
            "kicker": "Discover the Novel",
            "title": "Meet Pepe Miguel in A Coruña.",
            "copy": "Start with the book page for the full mystery hook, free preview, and available editions.",
            "href": url_for("book"),
            "label": "Explore the Book",
            "event": "pillar_to_book_click",
            "style": "article-btn-cyan",
        },
        "preview": {
            "kicker": "Read a Free Preview",
            "title": "Sample the opening before you buy.",
            "copy": "The Kindle preview lets you step into the atmosphere of the story in your browser.",
            "href": f"{url_for('book')}#preview",
            "label": "Read the Preview",
            "event": "pillar_preview_click",
            "style": "article-btn-outline",
        },
        "signed": {
            "kicker": "Signed #JoinTheCamino Edition",
            "title": "Order a signed physical copy direct from JSM.",
            "copy": "$15 + shipping. Direct-order copies are personally signed and include the #JoinTheCamino inscription.",
            "href": url_for("book_signed"),
            "label": "Order the Signed Edition",
            "event": "pillar_signed_copy_click",
            "style": "article-btn-gold",
        },
        "impact": {
            "kicker": "About JSM Cooperative",
            "title": "Stories that fund a better world.",
            "copy": "Learn how JSM Cooperative connects publishing, community, and mission-aligned nonprofit impact.",
            "href": url_for("about"),
            "label": "Learn About JSM",
            "event": "pillar_to_book_click",
            "style": "article-btn-outline",
        },
    }

    module = modules.get(kind)
    if not module:
        return ""

    return f"""
<aside class="article-conversion-card">
  <p class="article-conversion-kicker">{module["kicker"]}</p>
  <h3>{module["title"]}</h3>
  <p>{module["copy"]}</p>
  <a class="article-btn {module["style"]}" href="{module["href"]}" data-analytics-event="{module["event"]}" data-cta-location="pillar_article_{kind}">{module["label"]}</a>
</aside>
"""


def render_campaign_modules(body):
    return re.sub(
        r"\{\{\s*campaign_cta:([a-z_]+)\s*\}\}",
        lambda match: campaign_module_html(match.group(1)),
        body,
    )


def blog_subscription_cta(post):
    tags = {tag.lower() for tag in post.get("tags", [])}
    title = (post.get("title") or "").lower()
    slug = post.get("slug", "")

    cta = {
        "kicker": "Novel Subscription",
        "title": "Enjoy stories like this?",
        "copy": (
            "Join the JSM Novel Subscription for $20/month and receive new original "
            "fiction from JSM Cooperative."
        ),
        "label": "Explore the Novel Subscription",
    }

    if post.get("is_through_lens"):
        cta.update(
            {
                "title": "Want more story-rich journeys through place?",
                "copy": (
                    "The JSM Novel Subscription is $20/month and brings new original "
                    "fiction from JSM Cooperative to readers who enjoy atmosphere, mystery, and place."
                ),
            }
        )
    elif slug == "el-hombre-con-la-gorra":
        cta.update(
            {
                "title": "¿Quieres seguir leyendo historias de JSM?",
                "copy": (
                    "Únete a la JSM Novel Subscription por $20/month y recibe nueva "
                    "ficción original de JSM Cooperative."
                ),
                "label": "Ver la Novel Subscription",
            }
        )
    elif {"mindful diabetes", "alzheimer’s", "alzheimer's", "mission", "community"} & tags:
        cta.update(
            {
                "title": "Want stories to keep fueling impact?",
                "copy": (
                    "Join the JSM Novel Subscription for $20/month and receive new original "
                    "fiction while supporting JSM Cooperative's reader-powered mission."
                ),
            }
        )
    elif "ball cap" in title or "gorra" in title or "camino" in tags:
        cta.update(
            {
                "title": "Keep walking the Camino with JSM.",
                "copy": (
                    "The JSM Novel Subscription is $20/month and gives readers a recurring "
                    "way to receive new original fiction from JSM Cooperative."
                ),
            }
        )

    cta["href"] = url_for("novel_subscription")
    return cta


def public_sitemap_routes():
    routes = [
        ("home", {}),
        ("about", {}),
        ("book", {}),
        ("books_catalog", {}),
        ("cookbook_catalog", {}),
        *[("cookbook_detail", {"slug": book["slug"]}) for book in COOKBOOKS],
        ("blogs", {}),
        ("a_coruna_things_to_do", {}),
        ("a_coruna_literary_walking_tour", {}),
        ("a_coruna_through_the_lens", {}),
        ("projects", {}),
        ("donate", {}),
        ("team", {}),
        ("chapter_readings", {}),
        ("novel_subscription", {}),
        ("newsletter_page", {}),
        ("contact", {}),
        ("privacy", {}),
        ("terms", {}),
        ("instagram", {}),
        ("tiktok", {}),
        ("youtube", {}),
        ("book_signed", {}),
        ("mystery_book_spain", {}),
        ("book_that_gives_back", {}),
        ("free_book_preview", {}),
        ("spanish_ballcap", {}),
    ]

    for post in get_posts():
        endpoint = "blog_article" if post["slug"] == "mystery-memory-galicia-man-in-the-ball-cap" else "blog_detail"
        routes.append((endpoint, {"slug": post["slug"]}))

    return routes


@app.context_processor
def inject_globals():
    return {
        "nav_items": NAV_ITEMS,
        "site_name": app.config["SITE_NAME"],
        "site_domain": app.config["SITE_DOMAIN"],
        "contact_email": app.config["CONTACT_EMAIL"],
        "paypal_donate_button_id": app.config["PAYPAL_DONATE_BUTTON_ID"],
        "ga_measurement_id": app.config["GA_MEASUREMENT_ID"],
        "book_product": BOOK_PRODUCT,
        "book_retailers": BOOK_RETAILERS,
        "direct_checkout_configured": bool(app.config["BOOK_DIRECT_CHECKOUT_URL"]),
        "direct_checkout_provider": app.config["BOOK_DIRECT_PROVIDER"],
        "direct_checkout_price_amount": app.config["BOOK_DIRECT_PRICE_AMOUNT"],
        "direct_checkout_price_currency": app.config["BOOK_DIRECT_PRICE_CURRENCY"],
        "signed_book_images": SIGNED_BOOK_IMAGES,
        "signed_book_price_display": "$15 + shipping",
        "organization_schema": get_organization_schema(),
        "mailchimp_action_url": app.config["MAILCHIMP_ACTION_URL"],
        "mailchimp_honeypot_name": app.config["MAILCHIMP_HONEYPOT_NAME"],
        "admin_csrf_token": admin_csrf_token,
        "analytics_browser_config": {
            "enabled": analytics.analytics_enabled(app.config),
            "endpoint": url_for("collect_analytics_events") if request.endpoint and not request.path.startswith("/admin") else "",
            "environment": analytics.analytics_environment(app.config),
        },
        "current_year": datetime.now().year,
        "social_links": {
            "youtube": app.config["YOUTUBE_URL"],
            "tiktok": app.config["TIKTOK_URL"],
            "instagram": app.config["INSTAGRAM_URL"],
        },
    }


def slugify(text):
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9\s-]", "", text)
    text = re.sub(r"[\s_-]+", "-", text)
    return text.strip("-")



def parse_front_matter(raw):
    metadata = {}
    body = raw

    # Remove invisible BOM if a file was saved from another editor
    raw = raw.lstrip("\ufeff")

    # Match only real front matter delimiters on their own lines
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", raw, re.DOTALL)

    if match:
        header = match.group(1)
        body = match.group(2).strip()

        for line in header.splitlines():
            line = line.strip()

            if not line or ":" not in line:
                continue

            key, val = line.split(":", 1)

            key = key.strip().lower()
            val = val.strip()

            # Strip wrapping quotes only, not quotes inside the text
            if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                val = val[1:-1]

            metadata[key] = val

    return metadata, body


def parse_tag_list(tags):
    if isinstance(tags, str):
        return [t.strip() for t in tags.split(",") if t.strip()]

    return [str(t).strip() for t in tags if str(t).strip()]


def infer_blog_series(tags, existing_series=""):
    parsed_tags = parse_tag_list(tags)
    if existing_series == THROUGH_THE_LENS_SERIES or THROUGH_THE_LENS_SERIES in parsed_tags:
        return THROUGH_THE_LENS_SERIES

    return existing_series.strip()




def read_blog_file(path):
    raw = path.read_text(encoding="utf-8")
    metadata, body = parse_front_matter(raw)
    slug = path.stem
    rendered_body = render_campaign_modules(body)
    cover = metadata.get("cover", "/static/images/jsm-placeholder.svg")
    cover_webp = ""

    if cover.startswith("/static/"):
        cover_path = BASE_DIR / cover.removeprefix("/static/")
        webp_path = cover_path.with_suffix(".webp")
        if webp_path.exists():
            cover_webp = f"/static/{webp_path.relative_to(BASE_DIR / 'static')}"

    html = Markup(
        md.markdown(
            rendered_body,
            extensions=["extra", "toc", "tables", "attr_list"],
        )
    )

    tags = parse_tag_list(metadata.get("tags", ""))
    series = infer_blog_series(tags, metadata.get("series", "").strip())
    is_through_lens = series == THROUGH_THE_LENS_SERIES or THROUGH_THE_LENS_SERIES in tags

    generic_tags = {
        "A Coruña",
        "Galicia",
        THROUGH_THE_LENS_SERIES,
        "Travel",
        "City Life",
        "Storytelling",
        "Neighborhoods",
    }
    location = metadata.get("location", "").strip()
    if not location:
        location = next((tag for tag in tags if tag not in generic_tags), "")

    fallback_title = metadata.get("title", slug.replace("-", " ").title())
    fallback_excerpt = metadata.get("excerpt", body[:180].replace("\n", " ") + "...")

    return {
        "slug": slug,
        "title": fallback_title,
        "date": metadata.get("date", "Undated"),
        "author": metadata.get("author", "JSM Cooperative"),
        "excerpt": fallback_excerpt,
        "seo_title": metadata.get("seo_title", fallback_title),
        "meta_description": metadata.get("meta_description", fallback_excerpt),
        "og_title": metadata.get("og_title", metadata.get("seo_title", fallback_title)),
        "og_description": metadata.get("og_description", metadata.get("meta_description", fallback_excerpt)),
        "cover": cover,
        "cover_webp": cover_webp,
        "tags": tags,
        "series": series,
        "is_through_lens": is_through_lens,
        "location": location,
        "body": body,
        "html": html,
        "path": path,
    }


def get_posts():
    BLOG_DIR.mkdir(exist_ok=True)
    posts = []

    for path in BLOG_DIR.glob("*.md"):
        posts.append(read_blog_file(path))

    posts.sort(key=lambda p: p["date"], reverse=True)
    return posts


def get_through_the_lens_posts():
    return [post for post in get_posts() if post["is_through_lens"]]


def get_posts_by_slug(slugs):
    wanted = set(slugs)
    return {post["slug"]: post for post in get_posts() if post["slug"] in wanted}


def get_post(slug):
    path = BLOG_DIR / f"{slug}.md"

    if not path.exists():
        return None

    return read_blog_file(path)


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("admin_logged_in") or (os.getenv('COMMERCE_BRIDGE_TOKEN') and not session.get('admin_mfa_verified')):
            flash("Please log in first.", "warning")
            return redirect(url_for("admin_login"))

        return view(*args, **kwargs)

    return wrapper


def admin_csrf_token():
    token = session.get("admin_csrf_token")
    if not token:
        token = uuid.uuid4().hex
        session["admin_csrf_token"] = token
    return token


def validate_admin_csrf():
    expected = session.get("admin_csrf_token")
    submitted = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
    if not expected or not submitted or submitted != expected:
        abort(400)


def read_jsonl_records(path, limit=None):
    path = Path(path)
    if not path.exists():
        return []
    records = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records[-limit:] if limit else records


def parse_record_datetime(record):
    for key in ("received_at", "attempted_at", "event_create_time", "conversion_date_time"):
        value = record.get(key)
        if not value:
            continue
        try:
            if key == "conversion_date_time":
                return datetime.strptime(value, "%Y-%m-%d %H:%M:%S%z")
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            continue
    return None


def records_in_range(records, start, end):
    filtered = []
    for record in records:
        dt = parse_record_datetime(record)
        if dt and start <= dt.astimezone(timezone.utc) < end:
            filtered.append(record)
    return filtered


def verified_purchase_summary(config, start, end):
    records = records_in_range(read_jsonl_records(config["PAYPAL_VERIFIED_PURCHASE_LOG"]), start, end)
    deduped = {}
    for record in records:
        key = record.get("resource_id") or record.get("order_id") or record.get("event_id") or record.get("checkout_id")
        if key:
            deduped[key] = record
    purchases = list(deduped.values())
    revenue = 0.0
    attributed = 0
    organic = 0
    google_cpc = 0
    for record in purchases:
        try:
            revenue += float(record.get("value") or 0)
        except (TypeError, ValueError):
            pass
        if any(record.get(key) for key in ("gclid", "gbraid", "wbraid", "utm_source", "utm_medium", "utm_campaign")):
            attributed += 1
        if record.get("gclid") or record.get("gbraid") or record.get("wbraid") or str(record.get("utm_medium", "")).lower() in {"cpc", "ppc", "paid_search"}:
            google_cpc += 1
        elif str(record.get("utm_source", "")).lower() in {"google", "organic"} or str(record.get("utm_medium", "")).lower() == "organic":
            organic += 1
    return {
        "records": purchases,
        "count": len(purchases),
        "revenue": revenue,
        "revenue_label": analytics.money(revenue),
        "average_order_value": analytics.money(revenue / len(purchases)) if purchases else "$0.00",
        "attributed": attributed,
        "organic": organic,
        "google_cpc": google_cpc,
        "unattributed": max(0, len(purchases) - attributed),
    }


def google_ads_upload_summary(config, start, end):
    records = records_in_range(read_jsonl_records(config["GOOGLE_ADS_OFFLINE_CONVERSION_LOG"]), start, end)
    statuses = Counter(record.get("status", "unknown") for record in records)
    rows = [
        {"label": "Attempted", "count": len(records)},
        {"label": "Uploaded", "count": statuses.get("uploaded", 0)},
        {"label": "Partial Failure", "count": statuses.get("partial_failure", 0)},
        {"label": "Failed", "count": statuses.get("failed", 0)},
        {"label": "Skipped", "count": statuses.get("skipped", 0)},
    ]
    return {"rows": rows, "recent": records[-8:], "has_failures": bool(statuses.get("failed") or statuses.get("partial_failure"))}


def data_manager_connection_summary(config):
    customer_id = data_manager.customer_id_from_config(config)
    action_id = data_manager.purchase_conversion_action_id_from_config(config)
    validate_only = data_manager.validate_only_from_config(config)
    records = [
        record for record in read_jsonl_records(config["GOOGLE_ADS_OFFLINE_CONVERSION_LOG"])
        if record.get("event_name") == "signed_book_purchase_datamanager"
    ]
    successes = [record for record in records if record.get("status") in {"uploaded", "validated"}]
    failures = [record for record in records if record.get("status") == "failed"]

    if not customer_id or not action_id:
        status = "Configuration Missing"
        tone = "watch"
    elif validate_only:
        status = "Validation Only"
        tone = "watch"
    else:
        status = "Production"
        tone = "good"

    latest_success = successes[-1].get("attempted_at", "") if successes else ""
    latest_error = failures[-1].get("message") or failures[-1].get("reason") if failures else ""
    return {
        "configured": bool(customer_id and action_id),
        "status": status,
        "tone": tone,
        "validate_only": validate_only,
        "conversion_configured": bool(action_id),
        "last_successful_purchase_upload": latest_success,
        "last_error": (latest_error or "")[:160],
    }


def paypal_webhook_health(config):
    configured = bool(config.get("PAYPAL_WEBHOOK_ID") and config.get("PAYPAL_CLIENT_ID") and config.get("PAYPAL_CLIENT_SECRET"))
    records = read_jsonl_records(config["PAYPAL_WEBHOOK_EVENT_LOG"], limit=1)
    return {
        "configured": configured,
        "last_event": parse_record_datetime(records[-1]).isoformat(timespec="seconds") if records and parse_record_datetime(records[-1]) else "",
        "event_count": len(read_jsonl_records(config["PAYPAL_WEBHOOK_EVENT_LOG"])),
    }


def admin_visits_connection(config):
    path = Path(config["ADMIN_VISITS_DB_PATH"])
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=3)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA busy_timeout=3000")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS admin_dashboard_visits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_username TEXT NOT NULL,
            visited_at TEXT NOT NULL
        )
        """
    )
    connection.execute("CREATE INDEX IF NOT EXISTS idx_admin_dashboard_visits_user_time ON admin_dashboard_visits (admin_username, visited_at)")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS analytics_annotations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT 'Other',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            admin_username TEXT NOT NULL
        )
        """
    )
    connection.execute("CREATE INDEX IF NOT EXISTS idx_analytics_annotations_date ON analytics_annotations (date)")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS site_audit_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ran_at TEXT NOT NULL,
            status TEXT NOT NULL,
            summary_json TEXT NOT NULL DEFAULT '{}',
            results_json TEXT NOT NULL DEFAULT '{}',
            admin_username TEXT NOT NULL
        )
        """
    )
    connection.execute("CREATE INDEX IF NOT EXISTS idx_site_audit_runs_time ON site_audit_runs (ran_at)")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS external_report_cache (
            cache_key TEXT PRIMARY KEY,
            provider TEXT NOT NULL,
            status TEXT NOT NULL,
            last_attempted_at TEXT NOT NULL,
            last_successful_at TEXT,
            error_message TEXT NOT NULL DEFAULT '',
            payload_json TEXT NOT NULL DEFAULT '{}'
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS admin_dashboard_cache (
            cache_key TEXT PRIMARY KEY,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    connection.execute("CREATE INDEX IF NOT EXISTS idx_admin_dashboard_cache_created ON admin_dashboard_cache (created_at)")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS admin_dashboard_refresh_queue (
            cache_key TEXT PRIMARY KEY,
            args_json TEXT NOT NULL,
            requested_at TEXT NOT NULL
        )
        """
    )
    return connection


@contextmanager
def admin_db(config):
    connection = None
    owns_connection = True
    if has_request_context():
        connection = getattr(g, "_admin_db_connection", None)
        if connection is None:
            connection = admin_visits_connection(config)
            g._admin_db_connection = connection
        owns_connection = False
    else:
        connection = admin_visits_connection(config)
    try:
        yield connection
        connection.commit()
    finally:
        if owns_connection:
            connection.close()


@app.teardown_request
def close_admin_request_connection(_error=None):
    connection = g.pop("_admin_db_connection", None)
    if connection is not None:
        connection.close()


def previous_admin_dashboard_visit(config, admin_username):
    try:
        with admin_db(config) as connection:
            row = connection.execute(
                "SELECT visited_at FROM admin_dashboard_visits WHERE admin_username = ? ORDER BY visited_at DESC LIMIT 1",
                (admin_username,),
            ).fetchone()
        return row["visited_at"] if row else ""
    except sqlite3.Error:
        return ""


def record_admin_dashboard_visit(config, admin_username):
    try:
        with admin_db(config) as connection:
            connection.execute(
                "INSERT INTO admin_dashboard_visits (admin_username, visited_at) VALUES (?, ?)",
                (admin_username, analytics.utc_now_iso()),
            )
    except sqlite3.Error:
        return False
    return True


ANNOTATION_CATEGORIES = {"Content", "Google Ads", "SEO", "Website", "Book", "Campaign", "Other"}


def safe_annotation_category(value):
    value = (value or "Other").strip()
    return value if value in ANNOTATION_CATEGORIES else "Other"


def list_annotations(config, start=None, end=None, limit=25):
    clauses = []
    params = []
    if start:
        clauses.append("date >= ?")
        params.append(start.date().isoformat() if isinstance(start, datetime) else str(start))
    if end:
        clauses.append("date < ?")
        params.append(end.date().isoformat() if isinstance(end, datetime) else str(end))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    try:
        with admin_db(config) as connection:
            rows = connection.execute(
                f"SELECT * FROM analytics_annotations {where} ORDER BY date DESC, id DESC LIMIT ?",
                [*params, int(limit or 25)],
            ).fetchall()
        return [dict(row) for row in rows]
    except sqlite3.Error:
        return []


def create_annotation(config, form, admin_username):
    title = (form.get("title") or "").strip()[:120]
    date_value = analytics.parse_date(form.get("date"), datetime.now(timezone.utc).date()).isoformat()
    description = (form.get("description") or "").strip()[:1000]
    category = safe_annotation_category(form.get("category"))
    if not title:
        raise ValueError("Annotation title is required.")
    now = analytics.utc_now_iso()
    with admin_db(config) as connection:
        connection.execute(
            """
            INSERT INTO analytics_annotations (date, title, description, category, created_at, updated_at, admin_username)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (date_value, title, description, category, now, now, admin_username),
        )


def update_annotation(config, annotation_id, form):
    title = (form.get("title") or "").strip()[:120]
    date_value = analytics.parse_date(form.get("date"), datetime.now(timezone.utc).date()).isoformat()
    description = (form.get("description") or "").strip()[:1000]
    category = safe_annotation_category(form.get("category"))
    if not title:
        raise ValueError("Annotation title is required.")
    with admin_db(config) as connection:
        connection.execute(
            """
            UPDATE analytics_annotations
            SET date = ?, title = ?, description = ?, category = ?, updated_at = ?
            WHERE id = ?
            """,
            (date_value, title, description, category, analytics.utc_now_iso(), int(annotation_id)),
        )


def delete_annotation(config, annotation_id):
    with admin_db(config) as connection:
        connection.execute("DELETE FROM analytics_annotations WHERE id = ?", (int(annotation_id),))


def cache_age_label(iso_value):
    parsed = analytics.parse_datetime(iso_value)
    if not parsed:
        return ""
    seconds = max(0, int((datetime.now(timezone.utc) - parsed).total_seconds()))
    if seconds < 90:
        return "less than 2 minutes ago"
    if seconds < 3600:
        return f"{seconds // 60} minutes ago"
    if seconds < 86400:
        return f"{seconds // 3600} hours ago"
    return f"{seconds // 86400} days ago"


def read_external_cache(config, cache_key):
    try:
        with admin_db(config) as connection:
            row = connection.execute("SELECT * FROM external_report_cache WHERE cache_key = ?", (cache_key,)).fetchone()
        if not row:
            return None
        payload = json.loads(row["payload_json"] or "{}")
        return {**dict(row), "payload": payload}
    except (sqlite3.Error, json.JSONDecodeError):
        return None


def write_external_cache(config, cache_key, provider, status, payload=None, error_message="", successful=False):
    existing = read_external_cache(config, cache_key) or {}
    now = analytics.utc_now_iso()
    last_successful = now if successful else existing.get("last_successful_at")
    with admin_db(config) as connection:
        connection.execute(
            """
            INSERT INTO external_report_cache (
                cache_key, provider, status, last_attempted_at, last_successful_at, error_message, payload_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                provider = excluded.provider,
                status = excluded.status,
                last_attempted_at = excluded.last_attempted_at,
                last_successful_at = excluded.last_successful_at,
                error_message = excluded.error_message,
                payload_json = excluded.payload_json
            """,
            (
                cache_key,
                provider,
                status,
                now,
                last_successful,
                (error_message or "")[:500],
                json.dumps(payload or {}, sort_keys=True),
            ),
        )


def cache_is_fresh(cache_row, seconds):
    attempted = analytics.parse_datetime((cache_row or {}).get("last_attempted_at"))
    if not attempted:
        return False
    return (datetime.now(timezone.utc) - attempted).total_seconds() < int(seconds or 0)


def dashboard_cache_key(args=None):
    """Make equivalent admin filter URLs share one cached dashboard."""
    args = args or {}
    allowed = ("range", "start", "end", "environment")
    values = {key: str(args.get(key, "")) for key in allowed if args.get(key)}
    return "dashboard:" + json.dumps(values, sort_keys=True, separators=(",", ":"))


def read_dashboard_cache(config, args=None, allow_stale=False):
    try:
        with admin_db(config) as connection:
            row = connection.execute(
                "SELECT * FROM admin_dashboard_cache WHERE cache_key = ?",
                (dashboard_cache_key(args),),
            ).fetchone()
        if not row:
            return None
        created = analytics.parse_datetime(row["created_at"])
        fresh = bool(created and (datetime.now(timezone.utc) - created).total_seconds() < config["ADMIN_DASHBOARD_CACHE_SECONDS"])
        if not fresh and not allow_stale:
            return None
        return {"dashboard": json.loads(row["payload_json"]), "created_at": row["created_at"], "fresh": fresh}
    except (sqlite3.Error, json.JSONDecodeError, TypeError):
        return None


def write_dashboard_cache(config, args, dashboard):
    created_at = analytics.utc_now_iso()
    payload = json.dumps(dashboard, sort_keys=True, default=str)
    with admin_db(config) as connection:
        connection.execute(
            """
            INSERT INTO admin_dashboard_cache (cache_key, payload_json, created_at)
            VALUES (?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET payload_json = excluded.payload_json, created_at = excluded.created_at
            """,
            (dashboard_cache_key(args), payload, created_at),
        )
    return created_at


def enqueue_dashboard_refresh(config, args=None):
    args = {key: str(value) for key, value in (args or {}).items() if key in {"range", "start", "end", "environment"} and value}
    with admin_db(config) as connection:
        connection.execute(
            """
            INSERT INTO admin_dashboard_refresh_queue (cache_key, args_json, requested_at)
            VALUES (?, ?, ?)
            ON CONFLICT(cache_key) DO NOTHING
            """,
            (dashboard_cache_key(args), json.dumps(args, sort_keys=True), analytics.utc_now_iso()),
        )
    refresh_dashboard_cache_in_background(config)


def next_dashboard_refresh_job(config):
    with admin_db(config) as connection:
        row = connection.execute(
            "SELECT cache_key, args_json FROM admin_dashboard_refresh_queue ORDER BY requested_at ASC LIMIT 1"
        ).fetchone()
        if row:
            connection.execute("DELETE FROM admin_dashboard_refresh_queue WHERE cache_key = ?", (row["cache_key"],))
    if not row:
        return None
    try:
        return json.loads(row["args_json"])
    except json.JSONDecodeError:
        return {}


def refresh_dashboard_cache(config, args=None):
    """Expensive raw-event aggregation. Call this only from the worker."""
    started = time.perf_counter()
    dashboard = build_admin_dashboard(config, args or {}, refresh_external=False)
    created_at = write_dashboard_cache(config, args or {}, dashboard)
    app.logger.info(
        "admin_dashboard_cache_refreshed key=%s elapsed_ms=%d",
        dashboard_cache_key(args),
        (time.perf_counter() - started) * 1000,
    )
    return created_at


def refresh_dashboard_cache_in_background(config):
    """Process queued cache rebuilds without holding up the web request.

    This is deliberately an in-process daemon thread: the Heroku app runs one
    web dyno only, with no separately billed worker dyno.
    """
    if not DASHBOARD_CACHE_REFRESH_LOCK.acquire(blocking=False):
        return False

    def refresh():
        try:
            while True:
                args = next_dashboard_refresh_job(config)
                if args is None:
                    return
                try:
                    # Dashboard helpers create internal URLs, which need a
                    # request context even though this is not a web request.
                    with app.test_request_context("/admin", query_string=args):
                        refresh_dashboard_cache(config, args)
                        start, end, _ = analytics.date_range_from_args(args)
                        refresh_external_reports_in_background(config, start, end)
                except Exception:
                    app.logger.exception("admin dashboard background refresh failed")
                    enqueue_dashboard_refresh(config, args)
                    return
        finally:
            DASHBOARD_CACHE_REFRESH_LOCK.release()

    Thread(target=refresh, name="admin-dashboard-refresh", daemon=True).start()
    return True


def cached_google_ads_report(config, start, end):
    """Return the most recent campaign report without making a network request.

    This function is deliberately used by web requests. External API refreshes
    run in the worker so a slow provider cannot cause a Heroku H12 timeout.
    """
    cache_key = f"google_ads:{start.date().isoformat()}:{(end - timedelta(days=1)).date().isoformat()}"
    cached = read_external_cache(config, cache_key)
    if cached and cached.get("payload"):
        payload = dict(cached["payload"])
        timestamp = cached.get("last_successful_at") or cached.get("last_attempted_at")
        payload["cache_note"] = f"Cached report from {cache_age_label(timestamp)}. Refreshes run outside admin page loads."
        return payload
    return {
        "status": google_ads_connection_status(config),
        "rows": [],
        "topline": {},
        "last_attempted_at": "",
        "last_successful_at": "",
        "cache_note": "No cached report yet. It will appear after the reporting worker refreshes it.",
    }


def cached_search_console_report(config, start, end):
    """Return the most recent Search Console report without making a network request."""
    cache_key = f"search_console:{start.date().isoformat()}:{(end - timedelta(days=1)).date().isoformat()}"
    cached = read_external_cache(config, cache_key)
    if cached and cached.get("payload"):
        payload = dict(cached["payload"])
        timestamp = cached.get("last_successful_at") or cached.get("last_attempted_at")
        payload["cache_note"] = f"Cached report from {cache_age_label(timestamp)}. Refreshes run outside admin page loads."
        return payload
    return {
        "status": "Connected" if config.get("GOOGLE_SEARCH_CONSOLE_SITE_URL") and config.get("GOOGLE_SEARCH_CONSOLE_CREDENTIALS_JSON") else "Configuration Missing",
        "site_url": config.get("GOOGLE_SEARCH_CONSOLE_SITE_URL", ""),
        "topline": {},
        "queries": [],
        "pages": [],
        "opportunities": [],
        "last_attempted_at": "",
        "last_successful_at": "",
        "cache_note": "No cached report yet. It will appear after the reporting worker refreshes it.",
    }


def refresh_external_reports(config, start=None, end=None):
    """Refresh external reporting caches. Never call this directly from a request."""
    if start is None or end is None:
        start, end, _ = analytics.date_range_from_args({"range": "30d"})
    return {
        "google_ads": fetch_google_ads_report(config, start, end),
        "search_console": fetch_search_console_report(config, start, end),
    }


def refresh_external_reports_in_background(config, start, end):
    """Refresh stale reports after the response path has finished its work."""
    ads_key = f"google_ads:{start.date().isoformat()}:{(end - timedelta(days=1)).date().isoformat()}"
    search_key = f"search_console:{start.date().isoformat()}:{(end - timedelta(days=1)).date().isoformat()}"
    ads_is_fresh = cache_is_fresh(read_external_cache(config, ads_key), config.get("GOOGLE_ADS_REPORT_CACHE_SECONDS", 900))
    search_is_fresh = cache_is_fresh(read_external_cache(config, search_key), config.get("SEARCH_CONSOLE_REPORT_CACHE_SECONDS", 900))
    if ads_is_fresh and search_is_fresh:
        return False
    if not EXTERNAL_REPORT_REFRESH_LOCK.acquire(blocking=False):
        return False

    def refresh():
        try:
            refresh_external_reports(config, start, end)
        finally:
            EXTERNAL_REPORT_REFRESH_LOCK.release()

    Thread(target=refresh, name="external-report-refresh", daemon=True).start()
    return True


def google_ads_connection_status(config):
    required = {
        "developer_token": os.getenv("GOOGLE_ADS_DEVELOPER_TOKEN", "").strip(),
        "client_id": os.getenv("GOOGLE_ADS_CLIENT_ID", "").strip(),
        "client_secret": os.getenv("GOOGLE_ADS_CLIENT_SECRET", "").strip(),
        "refresh_token": os.getenv("GOOGLE_ADS_REFRESH_TOKEN", "").strip(),
        "customer_id": config.get("GOOGLE_ADS_CUSTOMER_ID", ""),
    }
    missing = [key for key, value in required.items() if not value]
    if not missing:
        return "Connected"
    if missing == ["developer_token"]:
        return "Developer Token Pending"
    return "Configuration Missing"


def error_status_from_exception(error):
    text = str(error).lower()
    if "permission" in text or "access" in text or "authorization" in text:
        return "Insufficient Permissions"
    if "auth" in text or "credential" in text or "token" in text:
        return "Authentication Error"
    return "API Unavailable"


def fetch_google_ads_report(config, start, end):
    cache_key = f"google_ads:{start.date().isoformat()}:{(end - timedelta(days=1)).date().isoformat()}"
    cached = read_external_cache(config, cache_key)
    if cached and cache_is_fresh(cached, config.get("GOOGLE_ADS_REPORT_CACHE_SECONDS", 900)):
        return cached["payload"]
    base = {
        "status": google_ads_connection_status(config),
        "rows": [],
        "topline": {},
        "last_attempted_at": analytics.utc_now_iso(),
        "last_successful_at": (cached or {}).get("last_successful_at", ""),
        "cache_note": "",
    }
    if base["status"] != "Connected":
        write_external_cache(config, cache_key, "google_ads", base["status"], base, successful=False)
        return base
    try:
        client = load_google_ads_client_from_env()
        service = client.get_service("GoogleAdsService")
        query = f"""
            SELECT
              campaign.id,
              campaign.name,
              campaign.status,
              metrics.impressions,
              metrics.clicks,
              metrics.ctr,
              metrics.average_cpc,
              metrics.cost_micros,
              metrics.conversions,
              metrics.conversions_value
            FROM campaign
            WHERE segments.date BETWEEN '{start.date().isoformat()}' AND '{(end - timedelta(days=1)).date().isoformat()}'
            ORDER BY metrics.cost_micros DESC
            LIMIT 50
        """
        rows = []
        totals = Counter()
        for batch in service.search_stream(customer_id=config["GOOGLE_ADS_CUSTOMER_ID"], query=query):
            for item in batch.results:
                metrics = item.metrics
                cost = float(metrics.cost_micros or 0) / 1_000_000
                clicks = int(metrics.clicks or 0)
                impressions = int(metrics.impressions or 0)
                rows.append(
                    {
                        "campaign": item.campaign.name,
                        "status": str(item.campaign.status).replace("CampaignStatus.", "").title(),
                        "impressions": impressions,
                        "clicks": clicks,
                        "ctr": analytics.percent_label(analytics.numeric_rate(clicks, impressions)),
                        "spend": cost,
                        "spend_label": analytics.money(cost),
                        "average_cpc": analytics.money(cost / clicks) if clicks else "-",
                        "google_ads_conversions": float(metrics.conversions or 0),
                        "google_ads_conversion_value": analytics.money(float(metrics.conversions_value or 0)),
                    }
                )
                totals["impressions"] += impressions
                totals["clicks"] += clicks
                totals["spend"] += cost
                totals["conversions"] += float(metrics.conversions or 0)
        payload = {
            **base,
            "status": "Connected",
            "rows": rows,
            "topline": {
                "impressions": totals["impressions"],
                "clicks": totals["clicks"],
                "spend": analytics.money(totals["spend"]),
                "conversions": totals["conversions"],
            },
            "last_successful_at": analytics.utc_now_iso(),
        }
        write_external_cache(config, cache_key, "google_ads", "Connected", payload, successful=True)
        return payload
    except Exception as error:
        fallback = (cached or {}).get("payload") or base
        fallback = {**fallback, "status": error_status_from_exception(error), "error": str(error)[:240], "last_attempted_at": analytics.utc_now_iso()}
        if cached and cached.get("last_successful_at"):
            fallback["cache_note"] = f"Using cached data from {cache_age_label(cached['last_successful_at'])}."
        write_external_cache(config, cache_key, "google_ads", fallback["status"], fallback, error_message=str(error), successful=False)
        return fallback


def fetch_search_console_report(config, start, end):
    cache_key = f"search_console:{start.date().isoformat()}:{(end - timedelta(days=1)).date().isoformat()}"
    cached = read_external_cache(config, cache_key)
    if cached and cache_is_fresh(cached, config.get("SEARCH_CONSOLE_REPORT_CACHE_SECONDS", 900)):
        return cached["payload"]
    base = {
        "status": "Connected" if config.get("GOOGLE_SEARCH_CONSOLE_SITE_URL") and config.get("GOOGLE_SEARCH_CONSOLE_CREDENTIALS_JSON") else "Configuration Missing",
        "site_url": config.get("GOOGLE_SEARCH_CONSOLE_SITE_URL", ""),
        "topline": {},
        "queries": [],
        "pages": [],
        "opportunities": [],
        "last_attempted_at": analytics.utc_now_iso(),
        "last_successful_at": (cached or {}).get("last_successful_at", ""),
        "cache_note": "",
    }
    if base["status"] != "Connected":
        write_external_cache(config, cache_key, "search_console", base["status"], base, successful=False)
        return base
    try:
        from google.oauth2 import service_account
        from googleapiclient.discovery import build

        raw_credentials = config["GOOGLE_SEARCH_CONSOLE_CREDENTIALS_JSON"]
        credentials_payload = json.loads(raw_credentials) if raw_credentials.startswith("{") else json.loads(Path(raw_credentials).read_text(encoding="utf-8"))
        credentials = service_account.Credentials.from_service_account_info(
            credentials_payload,
            scopes=["https://www.googleapis.com/auth/webmasters.readonly"],
        )
        service = build("searchconsole", "v1", credentials=credentials, cache_discovery=False)

        def query(dimensions):
            body = {
                "startDate": start.date().isoformat(),
                "endDate": (end - timedelta(days=1)).date().isoformat(),
                "dimensions": dimensions,
                "rowLimit": 50,
            }
            return service.searchanalytics().query(siteUrl=config["GOOGLE_SEARCH_CONSOLE_SITE_URL"], body=body).execute().get("rows", [])

        query_rows = query(["query"])
        page_rows = query(["page"])
        topline = Counter()
        queries = []
        for row in query_rows:
            clicks = int(row.get("clicks") or 0)
            impressions = int(row.get("impressions") or 0)
            topline["clicks"] += clicks
            topline["impressions"] += impressions
            queries.append(
                {
                    "query": (row.get("keys") or [""])[0],
                    "clicks": clicks,
                    "impressions": impressions,
                    "ctr": analytics.percent_label(row.get("ctr")),
                    "position": f"{float(row.get('position') or 0):.1f}",
                    "segment": classify_search_topic((row.get("keys") or [""])[0]),
                }
            )
        pages = [
            {
                "page": (row.get("keys") or [""])[0].replace(config["SITE_DOMAIN"].rstrip("/"), "") or "/",
                "clicks": int(row.get("clicks") or 0),
                "impressions": int(row.get("impressions") or 0),
                "ctr": analytics.percent_label(row.get("ctr")),
                "position": f"{float(row.get('position') or 0):.1f}",
            }
            for row in page_rows
        ]
        payload = {
            **base,
            "status": "Connected",
            "topline": {
                "clicks": topline["clicks"],
                "impressions": topline["impressions"],
                "ctr": analytics.percent_label(analytics.numeric_rate(topline["clicks"], topline["impressions"])),
            },
            "queries": queries,
            "pages": pages,
            "last_successful_at": analytics.utc_now_iso(),
        }
        payload["opportunities"] = search_console_opportunities(payload)
        write_external_cache(config, cache_key, "search_console", "Connected", payload, successful=True)
        return payload
    except Exception as error:
        fallback = (cached or {}).get("payload") or base
        fallback = {**fallback, "status": error_status_from_exception(error), "error": str(error)[:240], "last_attempted_at": analytics.utc_now_iso()}
        if cached and cached.get("last_successful_at"):
            fallback["cache_note"] = f"Using cached data from {cache_age_label(cached['last_successful_at'])}."
        write_external_cache(config, cache_key, "search_console", fallback["status"], fallback, error_message=str(error), successful=False)
        return fallback


def classify_search_topic(text):
    text = (text or "").lower()
    if "coruña" in text or "coruna" in text or "galicia" in text:
        return "A Coruña"
    if "book" in text or "novel" in text or "ball cap" in text or "ballcap" in text:
        return "Book"
    if "through the lens" in text or "lens" in text:
        return "Through the Lens"
    return "Other"


def search_console_opportunities(report):
    opportunities = []
    for row in report.get("queries", []):
        impressions = int(row.get("impressions") or 0)
        try:
            position = float(row.get("position") or 0)
        except ValueError:
            position = 0
        ctr_text = str(row.get("ctr") or "0").replace("%", "")
        try:
            ctr = float(ctr_text) / 100
        except ValueError:
            ctr = 0
        if impressions >= 100 and position <= 15 and ctr < 0.02:
            opportunities.append({"type": "High impressions / low CTR", "item": row["query"], "metric": f"{impressions} impressions · {row['ctr']} CTR · position {row['position']}", "recommendation": "Review title and search-result messaging."})
        elif impressions >= 50 and 8 <= position <= 20:
            opportunities.append({"type": "Near-page-one opportunity", "item": row["query"], "metric": f"Position {row['position']} · {impressions} impressions", "recommendation": "Strengthen internal linking and content depth."})
    return opportunities[:10]


def editorial_health_for_post(post, page_metrics=None):
    body = post.get("body") or ""
    checks = []

    def add(label, ok, weight=8, recommendation=""):
        checks.append({"label": label, "ok": bool(ok), "weight": weight, "recommendation": recommendation})

    add("Title", post.get("title") and post["title"] != post["slug"].replace("-", " ").title(), 10, "Add a specific editorial title.")
    add("Meta description / excerpt", len(post.get("excerpt") or "") >= 80, 10, "Write an excerpt of at least 80 characters.")
    add("Author", bool(post.get("author")), 6, "Add an author.")
    add("Publication date", bool(post.get("date") and post.get("date") != "Undated"), 8, "Add a publication date.")
    add("Tags", bool(post.get("tags")), 8, "Add useful tags.")
    add("Featured image", bool(post.get("cover") and "placeholder" not in post.get("cover", "")), 8, "Choose a primary visual.")
    add("Useful image alt text", not re.search(r"!\[\s*\]\(", body), 6, "Add alt text to inline Markdown images.")
    add("Internal links", bool(re.search(r"\]\(/(?!static/)", body) or re.search(r'href="/(?!static/)', body)), 10, "Add at least one internal journey link.")
    add("Book CTA", any(token in body for token in ("campaign_cta:signed", "campaign_cta:preview", "/book", "/book/signed")), 8, "Add a contextual book bridge where appropriate.")
    add("Newsletter CTA", "/newsletter" in body or "newsletter" in body.lower(), 6, "Consider a newsletter bridge for editorial readers.")
    add("Word count", len(re.findall(r"\w+", body)) >= 450, 8, "Expand thin articles when the topic warrants it.")
    add("Heading hierarchy", bool(re.search(r"^##\s+", body, re.MULTILINE)), 6, "Use section headings for scanability.")
    if post.get("is_through_lens"):
        add("A Coruña series metadata", post.get("series") == THROUGH_THE_LENS_SERIES, 8, "Keep A Coruña series metadata explicit.")
        add("Evergreen guide link", "/a-coruna/" in body, 8, "Link the article into the A Coruña guide or tour ecosystem.")

    earned = sum(check["weight"] for check in checks if check["ok"])
    possible = sum(check["weight"] for check in checks)
    score = round((earned / possible) * 100) if possible else 0
    status = "Strong" if score >= 85 else "Watch" if score >= 65 else "Needs Work"
    warnings = [check for check in checks if not check["ok"]]
    metrics = page_metrics or {}
    return {
        "score": score,
        "status": status,
        "checks": checks,
        "warnings": warnings,
        "traffic": metrics.get("views", 0),
        "engagement": metrics.get("engagement_rate_label", "No baseline"),
        "book_impact": metrics.get("book_actions", 0),
        "recommendations": [item["recommendation"] for item in warnings if item.get("recommendation")][:4],
    }


def editorial_health_summary(posts, summary):
    page_metrics = {row["page"]: row for row in summary.get("top_content", [])}
    rows = []
    for post in posts:
        health = editorial_health_for_post(post, page_metrics.get(f"/blogs/{post['slug']}", {}))
        rows.append({"post": post, **health})
    strong = sum(1 for row in rows if row["status"] == "Strong")
    warnings = sum(1 for row in rows if row["status"] == "Watch")
    needs_work = sum(1 for row in rows if row["status"] == "Needs Work")
    return {"rows": rows, "strong": strong, "warnings": warnings, "needs_work": needs_work}


def content_opportunity_matrix(summary):
    rows = []
    content = [row for row in summary.get("top_content", []) if row.get("views")]
    if not content:
        return rows
    views_midpoint = max(5, sorted([row["views"] for row in content])[len(content) // 2])
    action_midpoint = max(1, sorted([row["meaningful_actions"] for row in content])[len(content) // 2])
    for row in content:
        high_traffic = row["views"] >= views_midpoint
        high_action = row["meaningful_actions"] >= action_midpoint and row["sessions"] >= 3
        if high_traffic and high_action:
            label = "Winner"
        elif high_traffic:
            label = "Conversion Opportunity"
        elif high_action:
            label = "Distribution Opportunity"
        else:
            label = "Needs Review"
        rows.append({**row, "matrix_label": label})
    return rows[:20]


def a_coruna_editorial_intelligence(summary, search_console):
    lens = summary.get("through_lens_content", [])
    searches = [row for row in search_console.get("queries", []) if row.get("segment") == "A Coruña"]
    return {
        "most_searched_article": max(searches, key=lambda row: row.get("clicks", 0), default={}),
        "most_visited_article": max(lens, key=lambda row: row.get("views", 0), default={}),
        "most_engaged_article": max(lens, key=lambda row: row.get("engaged_sessions", 0), default={}),
        "best_book_driver": max(lens, key=lambda row: row.get("book_actions", 0), default={}),
        "content_gap_queries": [row for row in searches if int(row.get("impressions") or 0) >= 50 and int(row.get("clicks") or 0) == 0][:5],
    }


def internal_links_from_text(text):
    links = set(re.findall(r'href=["\'](/[^"\']+)["\']', text or ""))
    links.update(re.findall(r"\]\((/[^)]+)\)", text or ""))
    return {link.split("#", 1)[0].split("?", 1)[0] for link in links if not link.startswith("//")}


def static_refs_from_text(text):
    refs = set(re.findall(r'(?:src|href)=["\'](/static/[^"\']+)["\']', text or ""))
    refs.update(re.findall(r"!\[[^\]]*\]\((/static/[^)]+)\)", text or ""))
    return {ref.split("#", 1)[0].split("?", 1)[0] for ref in refs}


def route_status(client, path):
    try:
        response = client.get(path)
        return response.status_code
    except Exception:
        return 0


def run_site_audit(config, admin_username="admin"):
    known_routes = [
        "/", "/book", "/book/signed", "/blogs", "/a-coruna/things-to-do",
        "/a-coruna/literary-walking-tour", "/a-coruna/through-the-lens", "/newsletter",
        "/novel-subscription", "/donate", "/sitemap.xml", "/robots.txt", "/api/health",
    ]
    posts = get_posts()
    known_routes.extend(f"/blogs/{post['slug']}" for post in posts)
    route_rows = []
    broken_routes = []
    broken_links = []
    missing_media = []
    metadata_warnings = []
    publishing_warnings = []
    with app.test_client() as client:
        for path in known_routes:
            status = route_status(client, path)
            route_rows.append({"path": path, "status": status, "ok": 200 <= status < 400})
            if status >= 400 or status == 0:
                broken_routes.append({"path": path, "status": status})
        for post in posts:
            source = post.get("body") or ""
            for link in internal_links_from_text(source):
                if link.startswith("/static/"):
                    continue
                status = route_status(client, link)
                if status >= 400 or status == 0:
                    broken_links.append({"source": f"/blogs/{post['slug']}", "target": link, "status": status})
            for ref in static_refs_from_text(source) | {post.get("cover", "")}:
                if not ref or ref.startswith("http"):
                    continue
                local = BASE_DIR / "static" / ref.removeprefix("/static/")
                if ref.startswith("/static/") and not local.exists():
                    missing_media.append({"source": f"/blogs/{post['slug']}", "target": ref})
            health = editorial_health_for_post(post)
            if health["status"] != "Strong":
                metadata_warnings.append({"page": f"/blogs/{post['slug']}", "status": health["status"], "score": health["score"]})
            parsed_date = analytics.parse_datetime(post.get("date"))
            if not post.get("date") or post.get("date") == "Undated":
                publishing_warnings.append({"page": f"/blogs/{post['slug']}", "warning": "Missing publication date"})
            elif parsed_date and parsed_date.date() > datetime.now(timezone.utc).date():
                publishing_warnings.append({"page": f"/blogs/{post['slug']}", "warning": "Future-dated post"})
    summary = {
        "routes": "Healthy" if not broken_routes else f"{len(broken_routes)} warnings",
        "links": "Healthy" if not broken_links else f"{len(broken_links)} broken",
        "media": "Healthy" if not missing_media else f"{len(missing_media)} missing",
        "publishing": "Healthy" if not publishing_warnings else f"{len(publishing_warnings)} warnings",
        "content": "Healthy" if not metadata_warnings else f"{len(metadata_warnings)} warnings",
    }
    results = {
        "routes": route_rows,
        "broken_routes": broken_routes,
        "broken_links": broken_links[:50],
        "missing_media": missing_media[:50],
        "metadata_warnings": metadata_warnings[:50],
        "publishing_warnings": publishing_warnings[:50],
    }
    status = "Healthy" if not any([broken_routes, broken_links, missing_media, publishing_warnings]) else "Warnings"
    ran_at = analytics.utc_now_iso()
    with admin_db(config) as connection:
        connection.execute(
            "INSERT INTO site_audit_runs (ran_at, status, summary_json, results_json, admin_username) VALUES (?, ?, ?, ?, ?)",
            (ran_at, status, json.dumps(summary, sort_keys=True), json.dumps(results, sort_keys=True), admin_username),
        )
    return {"ran_at": ran_at, "status": status, "summary": summary, "results": results}


def latest_site_audit(config):
    try:
        with admin_db(config) as connection:
            row = connection.execute("SELECT * FROM site_audit_runs ORDER BY ran_at DESC, id DESC LIMIT 1").fetchone()
        if not row:
            return {"ran": False, "ran_at": "", "status": "Not Run", "summary": {}, "results": {}}
        return {
            "ran": True,
            "ran_at": row["ran_at"],
            "status": row["status"],
            "summary": json.loads(row["summary_json"] or "{}"),
            "results": json.loads(row["results_json"] or "{}"),
            "age_label": cache_age_label(row["ran_at"]),
        }
    except (sqlite3.Error, json.JSONDecodeError):
        return {"ran": False, "ran_at": "", "status": "Unavailable", "summary": {}, "results": {}}


def short_date_label(value):
    parsed = analytics.parse_datetime(value)
    if not parsed:
        return ""
    return parsed.strftime("%b %-d, %Y") if os.name != "nt" else parsed.strftime("%b %#d, %Y")


def dashboard_analytics_coverage(storage, start, end):
    event_count = int(storage.get("event_count") or 0)
    tracking_days = int(storage.get("tracking_days") or 0)
    first_recorded_at = storage.get("first_recorded_at") or ""
    last_recorded_at = storage.get("last_recorded_at") or ""
    first_dt = analytics.parse_datetime(first_recorded_at)
    previous_start = start - (end - start)
    if event_count <= 0:
        status = "No Data"
        tone = "low"
        headline = "Analytics waiting for public traffic"
        detail = "No first-party events have been recorded yet."
        comparison_available = False
        comparison_label = "Historical comparison unavailable"
    elif tracking_days < 7:
        status = "Learning"
        tone = "watch"
        headline = "Analytics Learning Mode"
        detail = "Period-over-period insights will activate after enough tracked history exists."
        comparison_available = False
        comparison_label = f"Tracking began {short_date_label(first_recorded_at)}"
    elif tracking_days < 30:
        status = "Limited History"
        tone = "watch"
        headline = "Analytics Limited History"
        detail = "Short-range comparisons may be useful; longer comparisons are still building."
        comparison_available = bool(first_dt and first_dt <= previous_start)
        comparison_label = "Historical comparison unavailable" if not comparison_available else "Comparison available"
    else:
        status = "Full Comparison Available"
        tone = "good"
        headline = "Analytics Healthy"
        detail = "Full-period comparison is available when the selected previous window is covered."
        comparison_available = bool(first_dt and first_dt <= previous_start)
        comparison_label = "Full period comparison available" if comparison_available else f"Tracking began {short_date_label(first_recorded_at)}"
    return {
        "status": status,
        "tone": tone,
        "headline": headline,
        "detail": detail,
        "comparison_available": comparison_available,
        "comparison_label": comparison_label,
        "first_recorded_at": first_recorded_at,
        "last_recorded_at": last_recorded_at,
        "tracking_days": tracking_days,
        "event_count": event_count,
        "coverage_start_date": storage.get("coverage_start_date") or first_recorded_at[:10],
        "coverage_end_date": storage.get("coverage_end_date") or last_recorded_at[:10],
        "tracking_since_label": short_date_label(first_recorded_at) or "Not started",
    }


def dashboard_stat(label, value, summary, key, help_text, coverage=None, comparison_text=None):
    comparison = summary.get("comparison", {}).get(key, {})
    change = comparison.get("label", "No previous activity")
    direction = comparison.get("direction", "flat")
    if comparison_text:
        change = comparison_text
    elif coverage and not coverage.get("comparison_available"):
        change = coverage.get("comparison_label") or "Historical comparison unavailable"
        direction = "flat"
    return {
        "label": label,
        "value": value,
        "previous": summary.get("previous", {}).get(key, 0),
        "change": change,
        "direction": direction,
        "help": help_text,
    }


def ranked_chart_rows(rows, label_key="label", value_key="count"):
    max_value = max([int(row.get(value_key) or 0) for row in rows] or [1])
    return [
        {
            "label": row.get(label_key) or row.get("page") or row.get("label") or "Untitled",
            "value": int(row.get(value_key) or 0),
            "width": max(4, round((int(row.get(value_key) or 0) / max(max_value, 1)) * 100, 1)),
        }
        for row in rows[:8]
    ]


def donut_chart(rows):
    colors = ["#00eaff", "#4efedc", "#facc15", "#38bdf8", "#22c55e", "#fb7185", "#a78bfa"]
    total = sum(int(row.get("count") or 0) for row in rows)
    if total <= 0:
        return {"segments": [], "gradient": "conic-gradient(rgba(148,163,184,.25) 0 100%)"}
    cursor = 0
    segments = []
    parts = []
    for index, row in enumerate(rows[:7]):
        value = int(row.get("count") or 0)
        if not value:
            continue
        percent = (value / total) * 100
        color = colors[index % len(colors)]
        parts.append(f"{color} {cursor:.2f}% {cursor + percent:.2f}%")
        cursor += percent
        segments.append({"label": row.get("label") or "Unknown", "count": value, "percent": f"{percent:.1f}%", "color": color})
    return {"segments": segments, "gradient": f"conic-gradient({', '.join(parts)})"}


def build_funnel(title, raw_steps, note):
    first = int(raw_steps[0][1] or 0) if raw_steps else 0
    previous = None
    steps = []
    for label, count, availability in raw_steps:
        count = int(count or 0)
        conversion = "Start" if previous is None else analytics.percent_label(analytics.numeric_rate(count, previous))
        steps.append(
            {
                "label": label,
                "count": count,
                "availability": availability,
                "conversion": conversion,
                "overall": analytics.percent_label(analytics.numeric_rate(count, first)) if first else "No starting activity",
                "dropoff": max(0, (previous or count) - count) if previous is not None else 0,
                "width": max(4, round((count / max(first, 1)) * 100, 1)) if count else 4,
            }
        )
        previous = count
    finding = "More activity is needed before this funnel can say anything useful."
    if first and steps[-1]["count"]:
        finding = f"{steps[-1]['label']} reached {steps[-1]['overall']} of the starting audience."
    return {"title": title, "steps": steps, "note": note, "finding": finding}


def dashboard_funnels(summary, verified):
    totals = summary["totals"]
    return {
        "signed_book": build_funnel(
            "Signed book funnel",
            [
                ("Signed-book exposure", totals.get("signed_copy_page_views", 0) + totals.get("signed_promo_impressions", 0), "Trackable interest"),
                ("Signed CTA / promo click", totals.get("signed_cta_clicks", 0) + totals.get("signed_promo_clicks", 0), "Interest only"),
                ("Checkout started", totals.get("direct_checkout_starts", 0), "Entered PayPal flow"),
                ("PayPal return", totals.get("paypal_returns", 0), "Return visit; not proof of payment"),
                ("Verified purchase", verified["count"], "PayPal webhook verified"),
            ],
            "Checkout starts and PayPal returns are intent signals. Only verified webhook purchases count as sales.",
        ),
        "book_discovery": build_funnel(
            "Book discovery funnel",
            [
                ("Book page view", totals.get("book_page_views", 0), "Trackable"),
                ("Preview / modal engagement", totals.get("book_preview_clicks", 0) + totals.get("purchase_modal_opens", 0), "Engagement"),
                ("Purchase option click", totals.get("retailer_clicks", 0) + totals.get("signed_cta_clicks", 0), "Outbound or direct intent"),
                ("Direct checkout started", totals.get("direct_checkout_starts", 0), "Signed-copy checkout only"),
            ],
            "External retailer clicks are outbound interest, not verified purchases.",
        ),
        "a_coruna": build_funnel(
            "A Coruña content journey",
            [
                ("A Coruña content", totals.get("a_coruna_page_views", 0), "Page views"),
                ("Through the Lens article", totals.get("through_lens_views", 0), "Series activity"),
                ("Guide / tour click", totals.get("literary_tour_clicks", 0) + totals.get("through_lens_article_clicks", 0), "Exploration"),
                ("Book click", totals.get("book_clicks_from_coruna", 0), "Book intent"),
                ("Signed-copy click", totals.get("signed_clicks_from_coruna", 0), "Signed-copy intent"),
                ("Checkout", totals.get("direct_checkout_starts", 0), "Entered checkout"),
            ],
            "This shows common movement signals; visitors do not have to follow the exact order.",
        ),
        "newsletter": build_funnel(
            "Newsletter funnel",
            [
                ("Form viewed", totals.get("newsletter_form_views", 0), "Trackable when form view is emitted"),
                ("Signup attempted", totals.get("newsletter_signup_attempts", 0), "Submitted form"),
                ("Successful signup event", totals.get("newsletter_signups", 0), "Only when submission success is known"),
            ],
            "The dashboard does not read Mailchimp subscribers unless a real API integration exists.",
        ),
        "camino": build_funnel(
            "Camino subscription funnel",
            [
                ("Subscription page view", totals.get("camino_page_views", 0), "Trackable"),
                ("Subscription CTA click", totals.get("camino_clicks", 0), "Intent"),
                ("PayPal approval callback", totals.get("camino_completions", 0), "Client approval signal; not ongoing subscription verification"),
            ],
            "Camino completions are PayPal approval callbacks from the current client integration.",
        ),
    }


def growth_scorecard(label, current, previous, explanation, action, comparison_available=True, comparison_label="Historical comparison unavailable"):
    comparison = analytics.compare_counts(current, previous)
    if not comparison_available:
        status = "Learning"
    elif int(current or 0) >= 25:
        status = "Strong"
    elif comparison["direction"] == "up":
        status = "Improving"
    elif int(current or 0) > 0:
        status = "Watch"
    else:
        status = "Insufficient data"
    return {
        "label": label,
        "status": status,
        "tone": "good" if status in {"Strong", "Improving"} else "watch" if status == "Watch" else "low",
        "current": current,
        "previous": previous,
        "change": comparison["label"] if comparison_available else comparison_label,
        "explanation": explanation,
        "action": action,
    }


def dashboard_growth_goals(config, summary, verified):
    totals = summary["totals"]
    defaults = [
        ("Monthly website sessions", totals.get("anonymous_sessions", 0), int(os.getenv("JSM_GOAL_MONTHLY_SESSIONS", "500")), "sessions", "Audience growth creates more chances for readers to find the book and Camino."),
        ("Newsletter signups", totals.get("newsletter_signups", 0), int(os.getenv("JSM_GOAL_NEWSLETTER_SIGNUPS", "50")), "signups", "Email gives JSM a repeatable relationship with readers."),
        ("Signed checkout starts", totals.get("direct_checkout_starts", 0), int(os.getenv("JSM_GOAL_CHECKOUT_STARTS", "25")), "starts", "Checkout starts show signed-copy buying intent."),
        ("Verified signed-copy sales", verified["count"], int(os.getenv("JSM_GOAL_VERIFIED_SALES", "10")), "sales", "Only verified PayPal webhook records count as direct sales."),
        ("A Coruña guide readers", totals.get("a_coruna_page_views", 0), int(os.getenv("JSM_GOAL_CORUNA_READERS", "300")), "views", "A Coruña content is a major discovery path into the book world."),
        ("Camino subscription approvals", totals.get("camino_completions", 0), int(os.getenv("JSM_GOAL_CAMINO_APPROVALS", "10")), "approvals", "Approvals show subscription-flow completion, pending provider verification."),
    ]
    goals = []
    for label, value, target, unit, why in defaults:
        progress = min(100, round((int(value or 0) / max(target, 1)) * 100))
        goals.append({"label": label, "value": value, "target": target, "unit": unit, "why": why, "progress": progress, "status": "On track" if progress >= 70 else "Building" if value else "No data"})
    return goals


def dashboard_opportunities(summary, verified, google_uploads):
    totals = summary["totals"]
    opportunities = []
    for row in summary.get("top_content", [])[:10]:
        if row["views"] >= 10 and row["book_actions"] == 0:
            opportunities.append({"priority": "High", "confidence": "High" if row["views"] >= 25 else "Medium", "title": f"High traffic / weak book conversion: {row['title']}", "metric": f"{row['views']} views; 0 book actions", "why": "This page is attracting attention without sending readers toward the book.", "action": "Test a stronger contextual book CTA.", "url": url_for("admin_analytics_page_report", page_path=row["page"])})
        if row["views"] >= 10 and row["newsletter_signups"] == 0 and row["purpose"] in {"Editorial", "A Coruña"}:
            opportunities.append({"priority": "Medium", "confidence": "Medium", "title": f"Newsletter opportunity: {row['title']}", "metric": f"{row['views']} views; 0 newsletter signups", "why": "Useful long-form traffic can become repeat readership.", "action": "Test an article-specific Camino newsletter CTA.", "url": url_for("admin_analytics_page_report", page_path=row["page"])})
    if totals.get("direct_checkout_starts", 0) >= 5 and verified["count"] < max(1, totals["direct_checkout_starts"] * 0.25):
        opportunities.append({"priority": "High", "confidence": "Medium", "title": "Signed-copy checkout leakage", "metric": f"{totals['direct_checkout_starts']} checkout starts; {verified['count']} verified purchases", "why": "The dashboard sees checkout intent but few verified sales.", "action": "Inspect PayPal completion, webhook delivery, and mobile checkout friction.", "url": url_for("admin_analytics") + "#books"})
    for row in summary.get("through_lens_content", [])[:5]:
        if row["views"] >= 8 and row["book_actions"] == 0:
            opportunities.append({"priority": "Medium", "confidence": "Medium", "title": f"A Coruña story can work harder: {row['title']}", "metric": f"{row['views']} series views; 0 book actions", "why": "Through the Lens traffic can bridge travel discovery into the book.", "action": "Strengthen the guide, tour, or book card in this article.", "url": url_for("admin_analytics_page_report", page_path=row["page"])})
    if google_uploads["has_failures"]:
        opportunities.append({"priority": "High", "confidence": "High", "title": "Google Ads upload failures", "metric": "Recent partial failures or failed uploads", "why": "Offline conversion health affects ad optimization diagnostics.", "action": "Open the Google Ads conversion log and fix the latest failure reason.", "url": url_for("admin_analytics") + "#campaigns"})
    if not opportunities:
        opportunities.append({"priority": "Low", "confidence": "Low", "title": "Keep building the baseline", "metric": "No urgent opportunity yet", "why": "The dashboard needs more public visitor behavior before ranking opportunities confidently.", "action": "Review after the next campaign, newsletter, or social push.", "url": ""})
    order = {"High": 0, "Medium": 1, "Low": 2}
    return sorted(opportunities, key=lambda item: (order.get(item["priority"], 9), item["title"]))[:10]


def rate_item(label, numerator, denominator, definition, minimum=1):
    if int(denominator or 0) < minimum:
        value = "Need more data" if denominator else "No baseline"
        tone = "low"
    else:
        value = analytics.percent_label(analytics.numeric_rate(numerator, denominator))
        tone = "good" if float(numerator or 0) > 0 else "watch"
    return {
        "label": label,
        "value": value,
        "numerator": int(numerator or 0),
        "denominator": int(denominator or 0),
        "definition": definition,
        "tone": tone,
    }


def dashboard_conversion_rates(summary, verified):
    totals = summary["totals"]
    return [
        rate_item(
            "Visitor -> Action",
            totals.get("meaningful_action_sessions", 0),
            totals.get("anonymous_sessions", 0),
            "Sessions with at least one meaningful action divided by anonymous sessions.",
            minimum=1,
        ),
        rate_item(
            "Book Visitor -> Action",
            totals.get("book_action_sessions", 0),
            totals.get("book_sessions", 0),
            "Book ecosystem sessions that produced at least one book action.",
            minimum=1,
        ),
        rate_item(
            "Signed Page -> Checkout",
            totals.get("direct_checkout_sessions", 0),
            totals.get("signed_copy_sessions", 0),
            "Unique /book/signed sessions that started direct checkout.",
            minimum=1,
        ),
        rate_item(
            "Checkout -> Verified",
            verified["count"],
            totals.get("direct_checkout_sessions", 0),
            "Verified PayPal purchases divided by unique checkout-start sessions. Identity linkage may be incomplete.",
            minimum=1,
        ),
        rate_item(
            "Newsletter Form -> Signup",
            totals.get("newsletter_signup_sessions", totals.get("newsletter_signups", 0)),
            totals.get("newsletter_form_sessions", totals.get("newsletter_form_views", 0)),
            "Successful signup sessions divided by sessions where the newsletter form was viewed.",
            minimum=1,
        ),
        rate_item(
            "Camino Visit -> Approval",
            totals.get("camino_completions", 0),
            totals.get("camino_sessions", 0),
            "PayPal approval callbacks divided by subscription-page sessions.",
            minimum=1,
        ),
    ]


def dashboard_pulse(summary, verified):
    totals = summary["totals"]
    pages_per_session = "No baseline"
    if totals.get("anonymous_sessions"):
        pages_per_session = f"{totals.get('page_views', 0) / totals.get('anonymous_sessions', 1):.1f}"
    top_page = (summary.get("top_pages") or [{}])[0]
    top_coruna = (summary.get("a_coruna_pages") or [{}])[0]
    top_article = (summary.get("through_lens_content") or [{}])[0]
    top_source = (summary.get("traffic_sources") or [{}])[0]
    top_campaign = (summary.get("campaign_performance") or [{}])[0]
    source_rows = {row["label"]: row["count"] for row in summary.get("traffic_sources", [])}
    return [
        {
            "label": "Audience",
            "items": [
                {"label": "Sessions", "value": totals.get("anonymous_sessions", 0)},
                {"label": "Page Views", "value": totals.get("page_views", 0)},
                {"label": "Pages / Session", "value": pages_per_session},
                {"label": "Action Rate", "value": analytics.percent_label(analytics.numeric_rate(totals.get("meaningful_action_sessions", 0), totals.get("anonymous_sessions", 0)))},
            ],
        },
        {
            "label": "Book",
            "items": [
                {"label": "Book Visitors", "value": totals.get("book_sessions", 0)},
                {"label": "Book Actions", "value": totals.get("book_actions", 0)},
                {"label": "Checkout Starts", "value": totals.get("direct_checkout_starts", 0)},
                {"label": "Verified Sales", "value": verified["count"]},
                {"label": "Verified Revenue", "value": verified["revenue_label"]},
            ],
        },
        {
            "label": "Content",
            "items": [
                {"label": "Top Page", "value": top_page.get("label") or "No data"},
                {"label": "Top A Coruña", "value": top_coruna.get("label") or "No data"},
                {"label": "Top Lens Article", "value": top_article.get("title") or "No data"},
                {"label": "Newsletter Signups", "value": totals.get("newsletter_signups", 0)},
            ],
        },
        {
            "label": "Acquisition",
            "items": [
                {"label": "Top Source", "value": top_source.get("label") or "No data"},
                {"label": "Top Campaign", "value": top_campaign.get("label") or "No data"},
                {"label": "Google CPC Sessions", "value": source_rows.get("Google CPC", 0)},
                {"label": "Organic Sessions", "value": source_rows.get("Google Organic", 0)},
            ],
        },
    ]


def score_priority_item(item):
    priority_score = {"High": 50, "Medium": 30, "Low": 10}.get(item.get("priority"), 10)
    confidence_score = {"High": 20, "Medium": 10, "Low": 0}.get(item.get("confidence"), 0)
    return priority_score + confidence_score + int(item.get("sample_size") or 0)


def dashboard_what_matters(summary, verified, opportunities, google_uploads, coverage):
    totals = summary["totals"]
    items = []
    if not coverage.get("comparison_available"):
        items.append({
            "category": "Operations",
            "priority": "High",
            "confidence": "High",
            "title": coverage["headline"],
            "metric": f"{coverage['tracking_days']} tracking days · {coverage['event_count']} events",
            "why": coverage["detail"],
            "action": "Use current-period totals, but wait for covered history before trusting growth comparisons.",
            "sample_size": coverage["event_count"],
        })
    for item in opportunities:
        candidate = dict(item)
        candidate.setdefault("category", "Opportunity")
        candidate["sample_size"] = max(totals.get("anonymous_sessions", 0), totals.get("page_views", 0))
        items.append(candidate)
    if totals.get("direct_checkout_sessions", 0) >= 10 and verified["count"] < totals.get("direct_checkout_sessions", 0):
        items.append({
            "category": "Conversion",
            "priority": "High",
            "confidence": "Medium",
            "title": "Signed checkout leakage",
            "metric": f"{totals.get('direct_checkout_sessions', 0)} checkout sessions; {verified['count']} verified purchases",
            "why": "Checkout starts are purchase intent, but verified PayPal purchases remain lower.",
            "action": "Inspect PayPal completion and webhook logs before increasing paid traffic.",
            "sample_size": totals.get("direct_checkout_sessions", 0),
        })
    if google_uploads["has_failures"]:
        items.append({
            "category": "Operations",
            "priority": "High",
            "confidence": "High",
            "title": "Google Ads upload warning",
            "metric": "Recent failed or partial upload attempts",
            "why": "Offline conversion upload health affects ad optimization diagnostics.",
            "action": "Review recent upload details in Campaigns.",
            "sample_size": 100,
        })
    ranked = sorted(items, key=score_priority_item, reverse=True)
    return ranked[:3] or [{
        "category": "Operations",
        "priority": "Low",
        "confidence": "Low",
        "title": "Keep building the baseline",
        "metric": "No urgent observations yet",
        "why": "The dashboard needs more visitor behavior before ranking changes confidently.",
        "action": "Check again after the next public traffic push.",
    }]


def dashboard_book_pulse(summary, verified):
    totals = summary["totals"]
    signed_rate = rate_item(
        "Signed visitor checkout rate",
        totals.get("direct_checkout_sessions", 0),
        totals.get("signed_copy_sessions", 0),
        "Unique /book/signed sessions that started checkout.",
        minimum=10,
    )
    if signed_rate["denominator"] < 10:
        statement = "Not enough signed-book traffic yet for a reliable conversion rate."
    else:
        statement = f"{signed_rate['value']} of signed-book visitors entered checkout."
    return {
        "metrics": [
            {"label": "Book Visitors", "value": totals.get("book_sessions", 0)},
            {"label": "Preview Engagement", "value": totals.get("book_preview_clicks", 0)},
            {"label": "Retailer Clicks", "value": totals.get("retailer_clicks", 0)},
            {"label": "Signed Book Visitors", "value": totals.get("signed_copy_sessions", 0)},
            {"label": "Checkout Starts", "value": totals.get("direct_checkout_starts", 0)},
            {"label": "Verified Purchases", "value": verified["count"]},
            {"label": "Verified Revenue", "value": verified["revenue_label"]},
        ],
        "statement": statement,
    }


def dashboard_data_quality(summary, storage, verified, coverage):
    quality = summary.get("data_quality", {})
    return [
        {"label": "Analytics coverage", "value": coverage["status"], "detail": f"{coverage['tracking_days']} days · {coverage['event_count']} events"},
        {"label": "Source attribution", "value": quality.get("source_attribution_rate", "No baseline"), "detail": "Session-level source coverage."},
        {"label": "Device metadata", "value": quality.get("device_metadata_rate", "No baseline"), "detail": "Events with device category."},
        {"label": "CTA location metadata", "value": quality.get("cta_position_rate", "No baseline"), "detail": "Meaningful actions with location metadata."},
        {"label": "Valid landing page", "value": quality.get("landing_page_rate", "No baseline"), "detail": "Events with landing page context."},
        {"label": "Unknown events", "value": quality.get("unknown_events", 0), "detail": "Unrecognized names stored as diagnostics."},
        {"label": "Verified purchases", "value": verified["count"], "detail": "Deduplicated PayPal webhook records."},
        {"label": "Storage health", "value": "OK" if storage.get("ok") else "Needs attention", "detail": storage.get("backend", "local")},
    ]


def google_ads_upload_detail_rows(google_uploads):
    rows = []
    for record in google_uploads.get("recent", [])[-12:][::-1]:
        rows.append({
            "time": record.get("attempted_at") or record.get("created_at") or "",
            "conversion_type": analytics.human_event_label(record.get("event_name") or record.get("conversion_type") or "conversion"),
            "status": record.get("status") or "unknown",
            "click_id_type": (record.get("click_id_type") or "none").upper(),
            "order": record.get("order_id") or record.get("checkout_id") or "-",
            "value": record.get("value") or "-",
            "reason": record.get("reason") or "-",
        })
    return rows


def live_activity_feed(events):
    important = []
    priority_events = analytics.MEANINGFUL_ACTION_EVENTS | {"verified_direct_purchase_completed"}
    for event in events:
        if event.get("event_name") not in priority_events:
            continue
        source = analytics.classify_source(event)
        detail_parts = [part for part in (source, (event.get("device_category") or "").title(), event.get("page_path")) if part]
        important.append({
            "time": event.get("occurred_at_label", ""),
            "label": event.get("human_label") or analytics.human_event_label(event.get("event_name")),
            "detail": " · ".join(detail_parts),
        })
    return important[:20]


def external_reporting_status(config):
    google_ads_configured = google_ads_connection_status(config) == "Connected"
    search_console_configured = bool(config.get("GOOGLE_SEARCH_CONSOLE_SITE_URL") and config.get("GOOGLE_SEARCH_CONSOLE_CREDENTIALS_JSON"))
    return {
        "google_ads": {
            "live": False,
            "status": "Connected" if google_ads_configured else google_ads_connection_status(config),
            "detail": "Read-only campaign reporting uses a short cache and will not block /admin. Offline upload health remains separate.",
            "configured": google_ads_configured,
        },
        "search_console": {
            "live": False,
            "status": "Connected" if search_console_configured else "Configuration Missing",
            "detail": "Connect Search Console with GOOGLE_SEARCH_CONSOLE_SITE_URL and GOOGLE_SEARCH_CONSOLE_CREDENTIALS_JSON to unlock query and impression data.",
            "configured": search_console_configured,
        },
    }


def safe_cost_label(cost, denominator):
    if not denominator:
        return "-"
    return analytics.money(float(cost or 0) / max(float(denominator or 0), 1))


def roas_label(revenue, spend):
    spend = float(spend or 0)
    if spend <= 0:
        return "-"
    return f"{float(revenue or 0) / spend:.2f}x"


def google_ads_campaign_rows(report, summary, verified):
    first_party = {row.get("label"): row for row in summary.get("campaign_performance", [])}
    rows = []
    for row in report.get("rows", []):
        campaign = row.get("campaign")
        jsm = first_party.get(campaign, {})
        spend = float(row.get("spend") or 0)
        purchases = int(jsm.get("verified_purchases") or 0)
        revenue = verified.get("revenue", 0) if purchases else 0
        rows.append(
            {
                **row,
                "jsm_sessions": jsm.get("sessions", 0),
                "engaged_sessions": "-",
                "book_actions": jsm.get("book_actions", 0),
                "checkout_starts": jsm.get("checkout_starts", 0),
                "verified_purchases": purchases,
                "verified_revenue": analytics.money(revenue) if revenue else "$0.00",
                "newsletter_signups": jsm.get("newsletter_signups", 0),
                "cost_per_jsm_session": safe_cost_label(spend, jsm.get("sessions", 0)),
                "cost_per_book_action": safe_cost_label(spend, jsm.get("book_actions", 0)),
                "cost_per_checkout": safe_cost_label(spend, jsm.get("checkout_starts", 0)),
                "cost_per_verified_purchase": safe_cost_label(spend, purchases),
                "roas": roas_label(revenue, spend),
                "attribution_confidence": "UTM / click-id match" if jsm else "Google Ads only",
            }
        )
    return rows


def google_ads_discrepancy(report, verified):
    conversions = sum(float(row.get("google_ads_conversions") or 0) for row in report.get("rows", []))
    return {
        "google_ads_conversions": f"{conversions:g}",
        "jsm_verified_purchases": verified.get("count", 0),
        "explanation": "These are separate systems and may differ due to attribution windows, cross-device behavior, upload timing, and conversion definitions.",
    }


def today_pulse(config, store, coverage):
    today = datetime.now(timezone.utc).date()
    start = datetime.combine(today, datetime.min.time(), timezone.utc)
    end = start + timedelta(days=1)
    yesterday_start = start - timedelta(days=1)
    try:
        today_summary = store.query_summary(start, end, {"environment": analytics.analytics_environment(config)})
        yesterday_summary = store.query_summary(yesterday_start, start, {"environment": analytics.analytics_environment(config)})
        recent = store.query_events(start - timedelta(hours=24), end, {"environment": analytics.analytics_environment(config)}, page=1, page_size=30)
    except Exception:
        today_summary = analytics.build_empty_summary()
        yesterday_summary = analytics.build_empty_summary()
        recent = {"events": []}
    verified = verified_purchase_summary(config, start, end)
    totals = today_summary["totals"]
    yesterday_totals = yesterday_summary["totals"]
    metrics = [
        {"label": "Visitors Today", "value": totals.get("anonymous_sessions", 0)},
        {"label": "Page Views Today", "value": totals.get("page_views", 0)},
        {"label": "Engaged Readers Today", "value": totals.get("engaged_sessions", 0)},
        {"label": "Meaningful Actions Today", "value": totals.get("meaningful_actions", 0)},
        {"label": "Book Actions Today", "value": totals.get("book_actions", 0)},
        {"label": "Checkout Starts Today", "value": totals.get("direct_checkout_starts", 0)},
        {"label": "Verified Purchases Today", "value": verified["count"]},
        {"label": "Verified Revenue Today", "value": verified["revenue_label"]},
        {"label": "Newsletter Signups Today", "value": totals.get("newsletter_signups", 0)},
    ]
    if coverage.get("tracking_days", 0) < 2:
        comparison = {"available": False, "label": "Yesterday comparison unavailable", "items": []}
    else:
        keys = [
            ("Sessions", "anonymous_sessions"),
            ("Engaged Sessions", "engaged_sessions"),
            ("Book Actions", "book_actions"),
            ("Checkout Starts", "direct_checkout_starts"),
        ]
        comparison = {
            "available": True,
            "label": "Today vs Yesterday",
            "items": [
                {"label": label, "today": totals.get(key, 0), "yesterday": yesterday_totals.get(key, 0), "change": analytics.compare_counts(totals.get(key, 0), yesterday_totals.get(key, 0))["label"]}
                for label, key in keys
            ],
        }
    return {"metrics": metrics, "comparison": comparison, "live_activity": live_activity_feed(recent.get("events", []))}


def verified_purchase_breakdown(records):
    buckets = {
        "Google CPC": {"count": 0, "revenue": 0.0},
        "Google Organic": {"count": 0, "revenue": 0.0},
        "Direct": {"count": 0, "revenue": 0.0},
        "Social": {"count": 0, "revenue": 0.0},
        "Email": {"count": 0, "revenue": 0.0},
        "Referral": {"count": 0, "revenue": 0.0},
        "Unattributed": {"count": 0, "revenue": 0.0},
    }
    for record in records:
        event = {
            "source": record.get("utm_source", ""),
            "medium": record.get("utm_medium", ""),
            "referrer_domain": record.get("referrer_domain", ""),
            "gclid": record.get("gclid", ""),
            "gbraid": record.get("gbraid", ""),
            "wbraid": record.get("wbraid", ""),
        }
        source = analytics.classify_source(event)
        if source in {"Instagram", "Facebook", "TikTok"}:
            source = "Social"
        elif source == "Newsletter / Email":
            source = "Email"
        elif source not in buckets:
            source = "Referral" if source == "Referral" else "Unattributed"
        try:
            revenue = float(record.get("value") or 0)
        except (TypeError, ValueError):
            revenue = 0
        buckets[source]["count"] += 1
        buckets[source]["revenue"] += revenue
    total = sum(row["count"] for row in buckets.values())
    return [
        {"source": source, "count": row["count"], "revenue": analytics.money(row["revenue"]), "share": analytics.percent_label(analytics.numeric_rate(row["count"], total))}
        for source, row in buckets.items()
        if row["count"] or source == "Unattributed"
    ]


def newsletter_quality(summary):
    source_rows = {row.get("label"): row.get("count", 0) for row in summary.get("newsletter_sources", [])}
    totals = summary["totals"]
    a_coruna_signups = sum(row.get("newsletter_signups", 0) for row in summary.get("top_content", []) if row.get("purpose") == "A Coruña")
    return {
        "top_signup_pages": summary.get("newsletter_pages", []),
        "top_signup_sources": summary.get("newsletter_sources", []),
        "organic_signup_rate": analytics.percent_label(analytics.numeric_rate(source_rows.get("Google Organic", 0), totals.get("newsletter_signups", 0))),
        "paid_signup_rate": analytics.percent_label(analytics.numeric_rate(source_rows.get("Google CPC", 0), totals.get("newsletter_signups", 0))),
        "a_coruna_signup_contribution": analytics.percent_label(analytics.numeric_rate(a_coruna_signups, totals.get("newsletter_signups", 0))),
    }


def camino_quality(summary):
    source = (summary.get("camino_sources") or [{}])[0]
    top_page = max([row for row in summary.get("top_content", []) if row.get("page") == "/novel-subscription" or row.get("purpose") == "A Coruña"], key=lambda row: row.get("camino_actions", row.get("views", 0)), default={})
    return {
        "top_acquisition_source": source.get("label", "No data"),
        "top_source_page": top_page.get("title", "No data"),
        "mobile_vs_desktop_completion": "Device-specific Camino completion data needs more events.",
        "a_coruna_transitions": summary["totals"].get("book_clicks_from_coruna", 0),
        "book_transitions": summary["totals"].get("camino_clicks", 0),
    }


def dashboard_since_last_visit(config, store, previous_visit):
    if not previous_visit:
        return {"has_previous": False, "previous_visit": "", "items": [], "observations": ["This is the first recorded admin visit for this user."]}
    previous_dt = analytics.parse_datetime(previous_visit)
    if not previous_dt:
        return {"has_previous": False, "previous_visit": "", "items": [], "observations": ["Previous admin visit could not be read safely."]}
    now = datetime.now(timezone.utc)
    try:
        summary = store.query_summary(previous_dt, now, {"environment": analytics.analytics_environment(config)})
    except Exception:
        return {"has_previous": True, "previous_visit": previous_visit, "items": [], "observations": ["Recent activity could not be loaded from analytics storage."]}
    totals = summary["totals"]
    verified = verified_purchase_summary(config, previous_dt, now)
    items = [
        {"label": "Sessions", "value": f"+{totals.get('anonymous_sessions', 0)}"},
        {"label": "Page views", "value": f"+{totals.get('page_views', 0)}"},
        {"label": "Book actions", "value": f"+{totals.get('book_actions', 0)}"},
        {"label": "Checkout starts", "value": f"+{totals.get('direct_checkout_starts', 0)}"},
        {"label": "Verified purchases", "value": f"+{verified['count']}"},
        {"label": "Verified revenue", "value": verified["revenue_label"]},
        {"label": "Newsletter signups", "value": f"+{totals.get('newsletter_signups', 0)}"},
    ]
    observations = []
    if summary.get("traffic_sources"):
        top_source = summary["traffic_sources"][0]
        observations.append(f"Most new traffic came from {top_source['label']}.")
    if summary.get("top_pages"):
        top_page = summary["top_pages"][0]
        observations.append(f"{top_page['label']} received the most new views.")
    if not observations:
        observations.append("No public visitor activity has arrived since the previous admin visit.")
    return {"has_previous": True, "previous_visit": previous_visit, "items": items, "observations": observations[:2]}


def dashboard_health_scores(config, storage, verified, google_uploads, google_ads_report=None, search_console_report=None, site_audit=None):
    paypal = paypal_webhook_health(config)
    data_manager_status = data_manager_connection_summary(config)
    tracking_status = "Configured"
    tracking_tone = "good"
    if not analytics.analytics_enabled(config):
        tracking_status = "Not Configured"
        tracking_tone = "low"
    elif int(storage.get("event_count") or 0) == 0:
        tracking_status = "Waiting"
        tracking_tone = "watch"
    elif int(storage.get("tracking_days") or 0) < 7:
        tracking_status = "Learning"
        tracking_tone = "watch"
    return [
        {"label": "Analytics Storage", "status": "Healthy" if storage.get("ok") else "Needs Attention", "value": storage.get("backend", "local"), "tone": "good" if storage.get("ok") else "watch", "help": "Durable SQLite event storage."},
        {"label": "First-Party Event Tracking", "status": tracking_status, "value": f"{storage.get('event_count', 0)} events", "tone": tracking_tone, "help": "Browser events post to the local analytics endpoint."},
        {"label": "PayPal Webhook", "status": "Configured" if paypal["configured"] else "Needs Attention", "value": paypal["last_event"] or "No recent events", "tone": "good" if paypal["configured"] else "watch", "help": "Webhook verifies signed-copy purchases."},
        {"label": "Verified Purchase Tracking", "status": "Active" if verified["count"] else "No Recent Data", "value": f"{verified['count']} purchases", "tone": "good" if verified["count"] else "low", "help": "Only completed PayPal webhook records."},
        {"label": "Google Ads API", "status": (google_ads_report or {}).get("status") or google_ads_connection_status(config), "value": (google_ads_report or {}).get("cache_note") or "Cached read reporting", "tone": "good" if (google_ads_report or {}).get("status") == "Connected" else "watch", "help": "Read-only reporting status; no secrets shown."},
        {"label": "Data Manager", "status": data_manager_status["status"], "value": data_manager_status["last_successful_purchase_upload"] or data_manager_status["last_error"] or "Signed-book purchase ingestion", "tone": data_manager_status["tone"], "help": "Verified PayPal purchases sent to Google Ads through Data Manager."},
        {"label": "Google Ads Uploads", "status": "Needs Attention" if google_uploads["has_failures"] else "Operational", "value": f"{sum(row['count'] for row in google_uploads['rows'][1:])} recent records", "tone": "watch" if google_uploads["has_failures"] else "good", "help": "Offline conversion upload attempts."},
        {"label": "Search Console", "status": (search_console_report or {}).get("status") or "Configuration Missing", "value": (search_console_report or {}).get("cache_note") or "SEO read reporting", "tone": "good" if (search_console_report or {}).get("status") == "Connected" else "watch", "help": "Query and page visibility reporting."},
        {"label": "Mailchimp", "status": "Configured" if config.get("MAILCHIMP_ACTION_URL") else "Not Configured", "value": "Forward form only", "tone": "good" if config.get("MAILCHIMP_ACTION_URL") else "low", "help": "No subscriber list is shown without API access."},
        {"label": "GA Measurement", "status": "Configured" if config.get("GA_MEASUREMENT_ID") else "Ads tag only", "value": "No secrets exposed", "tone": "good" if config.get("GA_MEASUREMENT_ID") else "watch", "help": "Public Google tag remains separate from first-party analytics."},
        {"label": "Blog Storage", "status": "Healthy" if BLOG_DIR.exists() else "Needs Attention", "value": f"{len(get_posts())} Markdown posts", "tone": "good" if BLOG_DIR.exists() else "watch", "help": "Markdown files remain the source of truth."},
        {"label": "Public Site Health", "status": (site_audit or {}).get("status") or "Not Run", "value": f"Last audit {(site_audit or {}).get('age_label', 'not run')}", "tone": "good" if (site_audit or {}).get("status") == "Healthy" else "watch", "help": "Bounded route, link, media, metadata, and publishing checks."},
    ]


def dashboard_report_links(args):
    clean = {key: args.get(key) for key in ("range", "start", "end") if args.get(key)}
    return {
        "print": url_for("admin_analytics_report", **clean),
        "board": url_for("admin_analytics_board_report", **clean),
        "daily": url_for("admin_analytics_named_export", kind="daily", **clean),
        "book": url_for("admin_analytics_named_export", kind="book", **clean),
        "content": url_for("admin_analytics_named_export", kind="content", **clean),
        "coruna": url_for("admin_analytics_named_export", kind="coruna", **clean),
        "campaigns": url_for("admin_analytics_named_export", kind="campaigns", **clean),
        "acquisition": url_for("admin_analytics_named_export", kind="acquisition", **clean),
        "engagement_content": url_for("admin_analytics_named_export", kind="engagement_content", **clean),
        "google_ads_uploads": url_for("admin_analytics_named_export", kind="google_ads_uploads", **clean),
        "google_ads_campaigns": url_for("admin_analytics_named_export", kind="google_ads_campaigns", **clean),
        "search_console_queries": url_for("admin_analytics_named_export", kind="search_console_queries", **clean),
        "search_console_pages": url_for("admin_analytics_named_export", kind="search_console_pages", **clean),
        "editorial_health": url_for("admin_analytics_named_export", kind="editorial_health", **clean),
        "site_audit": url_for("admin_analytics_named_export", kind="site_audit", **clean),
        "annotations": url_for("admin_analytics_named_export", kind="annotations", **clean),
        "purchases": url_for("admin_analytics_named_export", kind="purchases", **clean),
        "opportunities": url_for("admin_analytics_named_export", kind="opportunities", **clean),
        "events": url_for("admin_analytics_export", **clean),
    }


def dashboard_campaign_builder(config, args):
    page = args.get("campaign_page", "/book/signed")
    source = args.get("campaign_source", "newsletter")
    medium = args.get("campaign_medium", "email")
    campaign = args.get("campaign_name", "camino_reader_push")
    content = args.get("campaign_content", "signed_copy_cta")
    term = args.get("campaign_term", "")
    return {"page_path": page, "source": source, "medium": medium, "campaign": campaign, "content": content, "term": term, "url": analytics.build_campaign_url(config["SITE_DOMAIN"], page, source, medium, campaign, content, term)}


def dashboard_metric_definitions():
    return [
        "Page View: a first-party public page_view event; admin pages are excluded.",
        "Anonymous Session: a browser session identifier with no name or email attached.",
        "Pages / Session: public page_view events divided by anonymous sessions.",
        "Meaningful Action Rate: sessions with at least one meaningful action divided by anonymous sessions.",
        "Meaningful Action: a tracked book, newsletter, Camino, donation-intent, checkout, or A Coruña journey action.",
        "Book Page Views: exact /book page_view events. Book Ecosystem Views include /book and /book/* routes.",
        "Signed Book Page Views: exact /book/signed page_view events. Legacy signed_copy_page_view events are kept for compatibility but do not inflate canonical page views.",
        "Checkout Start: the visitor entered the PayPal signed-copy checkout flow. It is not a sale.",
        "PayPal Return: PayPal sent the visitor back to JSM. It is not proof of payment.",
        "Verified Purchase: a deduplicated completed-payment record from the verified PayPal webhook.",
        "Verified Revenue: gross value from verified signed-copy purchase records only.",
        "Donation Intent: donation buttons or PayPal donation opens. JSM does not currently verify donation revenue here.",
        "Newsletter Signup: counted only when the public implementation reports a successful provider submission.",
        "Camino Completion: current client-side PayPal approval callback, not verified ongoing subscription status.",
        "Engagement Rate: unique page sessions with engaged_30s or scroll_75 divided by page sessions.",
        "Acquisition -> Outcome: each session is attributed from its first usable landing UTM, click identifier, referrer, or page-view source context.",
        "Unknown Events: unrecognized event names are stored as unknown_event diagnostics instead of becoming official event types.",
    ]


def dashboard_pages_by_purpose(summary):
    buckets = []
    for purpose in ("Discovery", "Book", "Conversion", "A Coruña", "Editorial", "Community", "Support"):
        items = [row for row in summary.get("top_content", []) if row.get("purpose") == purpose]
        buckets.append({"label": purpose, "items": [{"page": row["page"], "title": row["title"], "count": row["views"]} for row in items[:5]]})
    return buckets


def dashboard_csv_export(kind, dashboard):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["JSM Cooperative analytics export"])
    writer.writerow(["Report", kind])
    writer.writerow(["Start", dashboard["start"]])
    writer.writerow(["End", dashboard["end"]])
    writer.writerow([])
    kind = re.sub(r"[^a-z_]", "", kind.lower())
    if kind == "daily":
        writer.writerow(["Date", "Page views", "Sessions", "Book actions", "Checkout starts", "Newsletter signups", "Donation clicks"])
        for row in dashboard["summary"].get("daily_trend", []):
            writer.writerow([row.get("day"), row.get("page_views", 0), row.get("sessions", 0), row.get("book_actions", 0), row.get("checkout_starts", 0), row.get("newsletter_signups", 0), row.get("donation_clicks", 0)])
    elif kind == "book":
        writer.writerow(["Metric", "Value"])
        for key in ("book_page_views", "signed_copy_page_views", "book_preview_clicks", "purchase_modal_opens", "signed_promo_impressions", "signed_promo_clicks", "retailer_clicks", "direct_checkout_starts", "paypal_returns"):
            writer.writerow([key, dashboard["summary"]["totals"].get(key, 0)])
        writer.writerow(["verified_purchases", dashboard["verified_purchases"]["count"]])
        writer.writerow(["verified_revenue", dashboard["verified_purchases"]["revenue_label"]])
    elif kind == "content":
        writer.writerow(["Page", "Title", "Purpose", "Views", "Sessions", "Book actions", "Newsletter signups", "Donation intent", "Meaningful actions"])
        for row in dashboard["summary"].get("top_content", []):
            writer.writerow([row.get("page"), row.get("title"), row.get("purpose"), row.get("views"), row.get("sessions"), row.get("book_actions"), row.get("newsletter_signups"), row.get("donation_clicks"), row.get("meaningful_actions")])
    elif kind == "coruna":
        writer.writerow(["Page", "Title", "Views", "Sessions", "Book actions", "Meaningful actions"])
        for row in dashboard["summary"].get("through_lens_content", []):
            writer.writerow([row.get("page"), row.get("title"), row.get("views"), row.get("sessions"), row.get("book_actions"), row.get("meaningful_actions")])
    elif kind == "campaigns":
        writer.writerow(["Campaign", "Source", "Medium", "Views", "Sessions", "Book actions", "Checkout starts", "Verified purchases", "Newsletter signups", "Camino actions", "Donation intent", "Meaningful actions", "Action rate"])
        for row in dashboard["summary"].get("campaign_performance", []):
            writer.writerow([row.get("label"), row.get("source"), row.get("medium"), row.get("views"), row.get("sessions"), row.get("book_actions"), row.get("checkout_starts"), row.get("verified_purchases"), row.get("newsletter_signups"), row.get("camino_actions"), row.get("donation_intent"), row.get("meaningful_actions"), row.get("action_rate_label")])
    elif kind == "acquisition":
        writer.writerow(["Source", "Sessions", "Page views", "Book action sessions", "Checkout sessions", "Verified purchase sessions", "Newsletter signup sessions", "Meaningful action rate"])
        for row in dashboard["summary"].get("acquisition_outcomes", []):
            writer.writerow([row.get("source"), row.get("sessions"), row.get("page_views"), row.get("book_actions"), row.get("checkout_starts"), row.get("verified_purchases"), row.get("newsletter_signups"), row.get("meaningful_action_rate")])
    elif kind == "engagement_content":
        writer.writerow(["Page", "Title", "Purpose", "Views", "Sessions", "30s engaged", "Scroll 50", "Scroll 75", "Scroll 90", "Engagement rate", "Book actions", "Newsletter signups", "Meaningful actions"])
        for row in dashboard["summary"].get("top_content", []):
            writer.writerow([row.get("page"), row.get("title"), row.get("purpose"), row.get("views"), row.get("sessions"), row.get("engaged_30s"), row.get("scroll_50"), row.get("scroll_75"), row.get("scroll_90"), row.get("engagement_rate_label"), row.get("book_actions"), row.get("newsletter_signups"), row.get("meaningful_actions")])
    elif kind == "google_ads_uploads":
        writer.writerow(["Time", "Conversion Type", "Status", "Click ID Type", "Order / Checkout", "Value", "Reason"])
        for row in dashboard.get("google_upload_detail_rows", []):
            writer.writerow([row.get("time"), row.get("conversion_type"), row.get("status"), row.get("click_id_type"), row.get("order"), row.get("value"), row.get("reason")])
    elif kind == "google_ads_campaigns":
        writer.writerow(["Campaign", "Status", "Impressions", "Clicks", "CTR", "Spend", "Average CPC", "Google Ads Conversions", "JSM Sessions", "Book Actions", "Checkout Starts", "Verified Purchases", "Verified Revenue", "Cost / JSM Session", "Cost / Book Action", "Cost / Checkout", "Cost / Verified Purchase", "ROAS", "Attribution Confidence"])
        for row in dashboard.get("google_ads_campaign_rows", []):
            writer.writerow([row.get("campaign"), row.get("status"), row.get("impressions"), row.get("clicks"), row.get("ctr"), row.get("spend_label"), row.get("average_cpc"), row.get("google_ads_conversions"), row.get("jsm_sessions"), row.get("book_actions"), row.get("checkout_starts"), row.get("verified_purchases"), row.get("verified_revenue"), row.get("cost_per_jsm_session"), row.get("cost_per_book_action"), row.get("cost_per_checkout"), row.get("cost_per_verified_purchase"), row.get("roas"), row.get("attribution_confidence")])
    elif kind == "search_console_queries":
        writer.writerow(["Query", "Segment", "Clicks", "Impressions", "CTR", "Average Position"])
        for row in dashboard.get("search_console", {}).get("queries", []):
            writer.writerow([row.get("query"), row.get("segment"), row.get("clicks"), row.get("impressions"), row.get("ctr"), row.get("position")])
    elif kind == "search_console_pages":
        writer.writerow(["Page", "Clicks", "Impressions", "CTR", "Average Position"])
        for row in dashboard.get("search_console_pages", []):
            writer.writerow([row.get("page"), row.get("clicks"), row.get("impressions"), row.get("ctr"), row.get("position")])
    elif kind == "editorial_health":
        writer.writerow(["Slug", "Title", "Score", "Status", "Traffic", "Engagement", "Book Impact", "Recommendations"])
        for row in dashboard.get("editorial_health", {}).get("rows", []):
            post = row.get("post", {})
            writer.writerow([post.get("slug"), post.get("title"), row.get("score"), row.get("status"), row.get("traffic"), row.get("engagement"), row.get("book_impact"), "; ".join(row.get("recommendations", []))])
    elif kind == "site_audit":
        writer.writerow(["Section", "Status"])
        for key, value in dashboard.get("site_audit", {}).get("summary", {}).items():
            writer.writerow([key, value])
    elif kind == "annotations":
        writer.writerow(["Date", "Category", "Title", "Description", "Created By"])
        for row in dashboard.get("annotations", []):
            writer.writerow([row.get("date"), row.get("category"), row.get("title"), row.get("description"), row.get("admin_username")])
    elif kind == "purchases":
        writer.writerow(["Order ID", "Checkout ID", "Event ID", "Value", "Currency", "Attributed", "Click ID type"])
        for row in dashboard["verified_purchases"].get("records", []):
            click_id = next((key for key in ("gclid", "gbraid", "wbraid") if row.get(key)), "")
            writer.writerow([row.get("order_id"), row.get("checkout_id"), row.get("event_id"), row.get("value"), row.get("currency"), "yes" if any(row.get(key) for key in ("utm_source", "utm_campaign", "gclid", "gbraid", "wbraid")) else "no", click_id])
    elif kind == "opportunities":
        writer.writerow(["Priority", "Confidence", "Title", "Metric", "Why", "Recommended action"])
        for row in dashboard["opportunities"]:
            writer.writerow([row.get("priority"), row.get("confidence"), row.get("title"), row.get("metric"), row.get("why"), row.get("action")])
    return output.getvalue()


def analytics_storage_backend_label(config, storage):
    configured_backend = (config.get("ANALYTICS_STORAGE_BACKEND") or "local").lower()
    if configured_backend == "remote":
        remote_url = config.get("ANALYTICS_REMOTE_BASE_URL") or ""
        remote_host = (urlsplit(remote_url).hostname or "").lower()
        if "randy" in remote_host or "randy" in remote_url.lower():
            return "Randy backup (remote)"
        return "Remote analytics"
    return storage.get("backend") or "local sqlite"


def build_admin_dashboard(config, args=None, previous_admin_visit="", refresh_external=False):
    args = args or {}
    started_at = time.perf_counter()

    def timed(name, callback):
        operation_started = time.perf_counter()
        result = callback()
        app.logger.info("admin_dashboard_timing operation=%s elapsed_ms=%d", name, (time.perf_counter() - operation_started) * 1000)
        return result

    start, end, range_name = analytics.date_range_from_args(args)
    filters = analytics.filters_from_args(args)
    filters.setdefault("environment", analytics.analytics_environment(config))
    store = analytics.analytics_store(config)
    storage = timed("storage_health", lambda: analytics.storage_health(config))
    try:
        summary = timed("query_summary", lambda: store.query_summary(start, end, filters))
        recent = timed("query_recent_events", lambda: store.query_events(start, end, filters, page=1, page_size=20))
    except Exception as error:
        summary = analytics.build_empty_summary()
        recent = {"events": [], "total": 0, "page": 1, "pages": 1}
        storage = {**storage, "ok": False, "error": str(error)}
    verified = timed("verified_purchase_summary", lambda: verified_purchase_summary(config, start, end))
    google_uploads = timed("google_ads_upload_summary", lambda: google_ads_upload_summary(config, start, end))
    data_manager_status = timed("data_manager_connection_summary", lambda: data_manager_connection_summary(config))
    # Never contact third-party reporting APIs during a web request. Heroku's
    # router has a 30-second request limit; cached reports keep /admin usable
    # even if Google is slow or temporarily unavailable.
    google_ads_report = cached_google_ads_report(config, start, end)
    search_console = cached_search_console_report(config, start, end)
    if refresh_external:
        refresh_external_reports_in_background(config, start, end)
    google_campaign_rows = timed("google_ads_campaign_rows", lambda: google_ads_campaign_rows(google_ads_report, summary, verified))
    site_audit = timed("latest_site_audit", lambda: latest_site_audit(config))
    storage["backend_label"] = analytics_storage_backend_label(config, storage)
    posts = timed("read_blog_posts", get_posts)
    editorial_health = timed("editorial_health", lambda: editorial_health_summary(posts, summary))
    annotations = timed("annotations", lambda: list_annotations(config, start, end, limit=30))
    recent_annotations = timed("recent_annotations", lambda: list_annotations(config, limit=6))
    totals = summary["totals"]
    coverage = timed("analytics_coverage", lambda: dashboard_analytics_coverage(storage, start, end))
    opportunities = timed("opportunities", lambda: dashboard_opportunities(summary, verified, google_uploads))
    what_matters = dashboard_what_matters(summary, verified, opportunities, google_uploads, coverage)
    growth_goals = dashboard_growth_goals(config, summary, verified)
    health_scores = dashboard_health_scores(config, storage, verified, google_uploads, google_ads_report, search_console, site_audit)
    today = timed("today_pulse", lambda: today_pulse(config, store, coverage))
    search_page_metrics = {row["page"]: row for row in summary.get("top_content", [])}
    search_console_pages = []
    for row in search_console.get("pages", []):
        page = row.get("page") or "/"
        metrics = search_page_metrics.get(page) or search_page_metrics.get(page.replace(config["SITE_DOMAIN"].rstrip("/"), ""))
        search_console_pages.append(
            {
                **row,
                "jsm_sessions": (metrics or {}).get("sessions", 0),
                "engagement_rate": (metrics or {}).get("engagement_rate_label", "No baseline"),
                "book_actions": (metrics or {}).get("book_actions", 0),
            }
        )
    content_matrix = content_opportunity_matrix(summary)
    coruna_editorial = a_coruna_editorial_intelligence(summary, search_console)
    purchase_breakdown = verified_purchase_breakdown(verified.get("records", []))
    newsletter = newsletter_quality(summary)
    camino = camino_quality(summary)
    total_google_spend = sum(float(row.get("spend") or 0) for row in google_ads_report.get("rows", []))
    book_economics = {
        "available": total_google_spend > 0,
        "verified_revenue": verified["revenue_label"],
        "ad_spend": analytics.money(total_google_spend),
        "verified_direct_roas": roas_label(verified.get("revenue", 0), total_google_spend),
        "cost_per_checkout": safe_cost_label(total_google_spend, totals.get("direct_checkout_starts", 0)),
        "cost_per_verified_purchase": safe_cost_label(total_google_spend, verified.get("count", 0)),
    }
    google_cpc_sessions = next((row.get("count", 0) for row in summary.get("traffic_sources", []) if row.get("label") == "Google CPC"), 0)
    insights = [
        f"This period reached {totals.get('anonymous_sessions', 0)} anonymous sessions and {totals.get('page_views', 0)} public page views.",
        f"Book interest produced {totals.get('book_actions', 0)} book actions and {totals.get('direct_checkout_starts', 0)} signed-copy checkout starts.",
        f"Verified signed-copy sales are {verified['count']} with {verified['revenue_label']} verified revenue.",
    ]
    if summary.get("top_pages"):
        top_page = summary["top_pages"][0]
        insights.append(f"Top page: {top_page['label']} with {top_page['count']} views.")
    if opportunities:
        insights.append(f"Top opportunity: {opportunities[0]['title']}.")
    stats = [
        dashboard_stat("Page Views", totals.get("page_views", 0), summary, "page_views", "Public first-party page views.", coverage=coverage),
        dashboard_stat("Anonymous Sessions", totals.get("anonymous_sessions", 0), summary, "anonymous_sessions", "Anonymous browser sessions, not identified people.", coverage=coverage),
        dashboard_stat("Meaningful Actions", totals.get("meaningful_actions", 0), summary, "meaningful_actions", "Book, newsletter, Camino, donation-intent, and journey actions.", coverage=coverage),
        dashboard_stat("Newsletter Signups", totals.get("newsletter_signups", 0), summary, "newsletter_signups", "Successful signup events only.", coverage=coverage),
        dashboard_stat("Signed Checkout Starts", totals.get("direct_checkout_starts", 0), summary, "direct_checkout_starts", "Entered signed-copy checkout flow.", coverage=coverage),
        dashboard_stat("Verified Signed-Book Sales", verified["count"], {"previous": {}, "comparison": {}}, "verified", "PayPal webhook verified purchases only.", comparison_text="Tracked from PayPal webhooks"),
        dashboard_stat("Verified Book Revenue", verified["revenue_label"], {"previous": {}, "comparison": {}}, "verified_revenue", "Revenue from verified purchase records only.", comparison_text="Tracked from PayPal webhooks"),
        dashboard_stat("Camino Completions", totals.get("camino_completions", 0), summary, "camino_completions", "PayPal approval callbacks, not ongoing subscription verification.", coverage=coverage),
    ]
    for event in recent["events"]:
        event["human_label"] = analytics.human_event_label(event["event_name"])
    live_activity = live_activity_feed(recent["events"])
    dashboard = {
        "storage_backend": storage.get("backend_label", storage.get("backend", "local sqlite")),
        "storage": storage,
        "analytics_coverage": coverage,
        "since_last_visit": dashboard_since_last_visit(config, store, previous_admin_visit) if previous_admin_visit else {"has_previous": False, "previous_visit": "", "items": [], "observations": ["Recent activity loads after the dashboard is visible."]},
        "range_name": range_name,
        "start": start.date().isoformat(),
        "end": (end - timedelta(days=1)).date().isoformat(),
        "filters": filters,
        "summary": summary,
        "verified_purchases": verified,
        "verified_purchase_breakdown": purchase_breakdown,
        "google_uploads": google_uploads,
        "google_ads_report": google_ads_report,
        "data_manager_status": data_manager_status,
        "google_ads_campaign_rows": google_campaign_rows,
        "google_ads_discrepancy": google_ads_discrepancy(google_ads_report, verified),
        "google_cpc_sessions": google_cpc_sessions,
        "stats": stats,
        "insights": insights,
        "today": today,
        "jsm_pulse": dashboard_pulse(summary, verified),
        "what_matters": what_matters,
        "conversion_rates": dashboard_conversion_rates(summary, verified),
        "book_pulse": dashboard_book_pulse(summary, verified),
        "book_economics": book_economics,
        "data_quality": dashboard_data_quality(summary, storage, verified, coverage),
        "external_reporting": external_reporting_status(config),
        "search_console": search_console,
        "search_console_pages": search_console_pages,
        "editorial_health": editorial_health,
        "content_matrix": content_matrix,
        "a_coruna_editorial": coruna_editorial,
        "site_audit": site_audit,
        "annotations": annotations,
        "recent_annotations": recent_annotations,
        "annotation_categories": sorted(ANNOTATION_CATEGORIES),
        "newsletter_quality": newsletter,
        "camino_quality": camino,
        "google_upload_detail_rows": google_ads_upload_detail_rows(google_uploads),
        "growth_scorecards": [
            growth_scorecard("Audience Growth", totals.get("anonymous_sessions", 0), summary["previous"].get("anonymous_sessions", 0), "Anonymous sessions in this period.", "Share the strongest page through the best current source.", coverage["comparison_available"], coverage["comparison_label"]),
            growth_scorecard("Book Interest", totals.get("book_actions", 0), summary["previous"].get("book_actions", 0), "Preview, modal, retailer, signed-copy, and book journey actions.", "Promote the page with the strongest book-action rate.", coverage["comparison_available"], coverage["comparison_label"]),
            growth_scorecard("Signed Copy Conversion", verified["count"], 0, "Verified PayPal sales only.", "Reduce checkout leakage before scaling paid traffic.", False, "Tracked from PayPal webhooks"),
            growth_scorecard("Content Discovery", len(summary.get("top_content", [])), 0, "Pages with measurable activity.", "Strengthen CTAs on high-traffic low-action pages.", False, "Current content baseline"),
            growth_scorecard("Newsletter Growth", totals.get("newsletter_signups", 0), summary["previous"].get("newsletter_signups", 0), "Successful newsletter signup events.", "Test a clearer Camino promise on editorial pages.", coverage["comparison_available"], coverage["comparison_label"]),
            growth_scorecard("A Coruña Engagement", totals.get("a_coruna_page_views", 0), summary["previous"].get("a_coruna_page_views", 0), "A Coruña pages and series views.", "Bridge the strongest A Coruña article into the book.", coverage["comparison_available"], coverage["comparison_label"]),
            growth_scorecard("Camino Interest", totals.get("camino_clicks", 0), summary["previous"].get("camino_clicks", 0), "Subscription CTA clicks.", "Clarify subscription status and next steps near PayPal.", coverage["comparison_available"], coverage["comparison_label"]),
            growth_scorecard("Campaign Efficiency", sum(row.get("meaningful_actions", 0) for row in summary.get("campaign_performance", [])), 0, "Meaningful actions from tracked campaigns.", "Use campaign links for every newsletter and social push.", False, "Current campaign baseline"),
        ],
        "growth_goals": growth_goals,
        "weekly_brief": insights[:4],
        "monthly_brief": insights + [f"Next step: {opportunities[0]['action']}"],
        "recommended_actions": [{"priority": item["priority"], "title": item["title"], "why": item["why"], "next_step": item["action"], "page": ""} for item in opportunities[:4]],
        "growth_experiments": [
            {"status": "Ready", "title": "Signed-copy CTA on A Coruña pages", "why": "A Coruña content can bridge discovery into the novel.", "action": "Test contextual signed-copy copy on top Through the Lens articles.", "measure": "Book actions and checkout starts."},
            {"status": "Ready", "title": "Newsletter promise on long-form posts", "why": "Editorial readers may subscribe before buying.", "action": "Move the Camino signup higher on high-traffic articles.", "measure": "Newsletter signup rate by page."},
            {"status": "Backlog", "title": "Literary tour as middle CTA", "why": "Travel readers may need one more A Coruña step before the book.", "action": "Compare tour CTA versus direct book CTA.", "measure": "Tour clicks, book clicks, and signed-copy starts."},
        ],
        "opportunities": opportunities,
        "anomaly_alerts": [{"title": "No analytics events recorded recently", "detail": "No first-party events exist yet for this date range.", "action": "Visit a public page after deployment or confirm the analytics endpoint.", "tone": "watch"}] if not totals.get("page_views") else ([{"title": "Google Ads upload issue", "detail": "Recent offline conversion uploads failed or partially failed.", "action": "Review the latest upload log entries.", "tone": "watch"}] if google_uploads["has_failures"] else [{"title": "No unusual warnings", "detail": "Nothing crossed the dashboard's lightweight alert thresholds.", "action": "Keep collecting baseline activity.", "tone": "good"}]),
        "health_scores": health_scores,
        "top_paths": [{"path": row["label"], "count": row["count"]} for row in summary.get("top_pages", [])],
        "chart_blocks": {"top_pages": ranked_chart_rows(summary.get("top_pages", [])), "traffic_sources": donut_chart(summary.get("traffic_sources", [])), "devices": donut_chart(summary.get("device_categories", [])), "top_content": ranked_chart_rows(summary.get("top_content", []), "title", "views")},
        "funnels": dashboard_funnels(summary, verified),
        "pages_by_purpose": dashboard_pages_by_purpose(summary),
        "missed_opportunities": [row for row in summary.get("top_content", []) if row["views"] >= 10 and row["meaningful_actions"] == 0][:10],
        "device_insights": [f"{row['label'].title()} represents {row['count']} tracked events." for row in summary.get("device_categories", [])[:3]] or ["Device insights will appear after public activity is recorded."],
        "recent_events": recent["events"],
        "live_activity": live_activity,
        "metric_definitions": dashboard_metric_definitions(),
        "report_links": dashboard_report_links(args),
        "campaign_builder": dashboard_campaign_builder(config, args),
        "board_update": [
            {"label": "Analytics coverage", "value": coverage["status"], "note": f"Tracking since {coverage['tracking_since_label']}; {coverage['comparison_label']}."},
            {"label": "Audience", "value": totals.get("anonymous_sessions", 0), "note": "Anonymous sessions, not identified people."},
            {"label": "Book engagement", "value": totals.get("book_actions", 0), "note": "Book actions are interest signals."},
            {"label": "Verified direct sales", "value": verified["count"], "note": f"{verified['revenue_label']} verified revenue."},
            {"label": "Newsletter", "value": totals.get("newsletter_signups", 0), "note": "Successful signup events only."},
            {"label": "Camino activity", "value": totals.get("camino_clicks", 0), "note": "CTA clicks and approvals are separate from subscription verification."},
            {"label": "Support intent", "value": totals.get("donation_clicks", 0), "note": "Donation clicks are not verified donations."},
            {"label": "Top opportunity", "value": opportunities[0]["title"], "note": opportunities[0]["action"]},
        ],
        "trend_max": max(1, max([row.get("page_views", 0) + row.get("book_actions", 0) for row in summary.get("daily_trend", [])] or [1])),
        "rates": {
            "newsletter": analytics.click_rate(totals.get("newsletter_signups", 0), totals.get("newsletter_signup_attempts", 0)),
            "donation": analytics.click_rate(totals.get("donation_clicks", 0), totals.get("donation_page_views", 0)),
            "camino": analytics.click_rate(totals.get("camino_completions", 0), totals.get("camino_clicks", 0)),
            "purchase": analytics.click_rate(verified["count"], totals.get("direct_checkout_starts", 0)),
        },
    }
    app.logger.info("admin_dashboard_timing operation=total elapsed_ms=%d", (time.perf_counter() - started_at) * 1000)
    return dashboard


def save_blog_revision(post, actor="admin"):
    if not post or not post.get("path") or not Path(post["path"]).exists():
        return None
    revision_dir = BASE_DIR / "data" / "blog_revisions" / post["slug"]
    revision_dir.mkdir(parents=True, exist_ok=True)
    timestamp = utc_now().strftime("%Y%m%d%H%M%S")
    target = revision_dir / f"{timestamp}.md"
    target.write_text(Path(post["path"]).read_text(encoding="utf-8"), encoding="utf-8")
    metadata = revision_dir / f"{timestamp}.json"
    metadata.write_text(json.dumps({"created_at": utc_now().isoformat(timespec="seconds"), "actor": actor}, sort_keys=True), encoding="utf-8")
    return target


def blog_revisions(slug):
    revision_dir = BASE_DIR / "data" / "blog_revisions" / slug
    if not revision_dir.exists():
        return []
    revisions = []
    for path in sorted(revision_dir.glob("*.md"), reverse=True):
        metadata_path = path.with_suffix(".json")
        metadata = {}
        if metadata_path.exists():
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                metadata = {}
        revisions.append({"id": path.stem, "path": path, "created_at": metadata.get("created_at", path.stem), "actor": metadata.get("actor", "admin")})
    return revisions


def build_mailto_url(name, email, subject, message):
    contact_email = app.config["CONTACT_EMAIL"]

    safe_subject = subject or "JSM Cooperative Website Inquiry"

    body = f"""Name: {name}
Email: {email}

Message:
{message}
"""

    query = urlencode(
        {
            "subject": safe_subject,
            "body": body,
        },
        quote_via=quote,
    )

    return f"mailto:{contact_email}?{query}"


def build_mailchimp_payload(email, first_name="", last_name="", phone=""):
    payload = {
        "EMAIL": email,
        "FNAME": first_name,
        "LNAME": last_name,
        "PHONE": phone,
    }

    honeypot_name = app.config.get("MAILCHIMP_HONEYPOT_NAME", "").strip()
    if honeypot_name:
        payload[honeypot_name] = ""

    return payload


def submit_to_mailchimp(email, first_name="", last_name="", phone=""):
    action_url = app.config["MAILCHIMP_ACTION_URL"]

    if not action_url:
        raise RuntimeError("MAILCHIMP_ACTION_URL is not configured.")

    payload = build_mailchimp_payload(email, first_name, last_name, phone)
    encoded_payload = urlencode(payload).encode("utf-8")

    req = Request(
        action_url,
        data=encoded_payload,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "Mozilla/5.0 JSMCoop-Flask",
        },
        method="POST",
    )

    with urlopen(req, timeout=12) as response:
        return response.status < 400


def render_mailchimp_forward_form(email, first_name="", last_name="", phone=""):
    action_url = app.config["MAILCHIMP_ACTION_URL"]

    if not action_url:
        flash("Newsletter signup is temporarily unavailable. Please try again soon.", "error")
        return redirect(url_for("newsletter_page"))

    payload = build_mailchimp_payload(email, first_name, last_name, phone)

    return render_template_string(
        """
        <!doctype html>
        <html lang="en">
        <head>
          <meta charset="utf-8">
          <meta name="viewport" content="width=device-width, initial-scale=1">
          <title>Joining The Camino...</title>
          <style>
            body {
              margin: 0;
              min-height: 100vh;
              display: grid;
              place-items: center;
              background:
                radial-gradient(circle at top, rgba(0,234,255,0.15), transparent 35%),
                linear-gradient(180deg, #06101f, #020617);
              color: #e5e7eb;
              font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
            }

            .card {
              width: min(92vw, 520px);
              padding: 2rem;
              border-radius: 28px;
              background: rgba(255,255,255,0.06);
              border: 1px solid rgba(255,255,255,0.12);
              box-shadow: 0 24px 70px rgba(0,0,0,0.32);
              text-align: center;
            }

            h1 {
              margin: 0 0 0.75rem;
              color: #ffffff;
              letter-spacing: -0.04em;
            }

            p {
              color: rgba(203,213,225,0.82);
              line-height: 1.65;
            }

            button {
              margin-top: 1rem;
              border: 0;
              border-radius: 999px;
              padding: 0.85rem 1.25rem;
              font-weight: 900;
              cursor: pointer;
              color: #031016;
              background: linear-gradient(135deg, #00eaff, #4efedc);
            }
          </style>
        </head>

        <body>
          <main class="card">
            <h1>Joining The Camino...</h1>
            <p>
              We are securely sending your signup to Mailchimp.
              If nothing happens automatically, click the button below.
            </p>

            <form id="mailchimp-forward" action="{{ action_url }}" method="post">
              {% for key, value in payload.items() %}
                <input type="hidden" name="{{ key }}" value="{{ value }}">
              {% endfor %}

              <button type="submit">Continue</button>
            </form>
          </main>

          <script>
            document.addEventListener("DOMContentLoaded", function () {
              document.getElementById("mailchimp-forward").submit();
            });
          </script>
        </body>
        </html>
        """,
        action_url=action_url,
        payload=payload,
    )


@app.route("/")
def home():
    posts = get_posts()[:3]
    return render_public_template("index.html", "home", title="Home", posts=posts)


@app.route("/about")
def about():
    return render_public_template("about.html", "about", title="About")


@app.route("/book")
def book():
    page_meta = {
        "hreflang": {
            "en": absolute_url("/book"),
            "es": absolute_url("/es/el-hombre-de-la-gorra"),
        },
    }
    schemas = [
        get_book_schema(),
        get_breadcrumb_schema(
            [
                {"name": "Home", "url": "/"},
                {"name": BOOK_PRODUCT["title"], "url": "/book"},
            ]
        ),
    ]
    return render_public_template(
        "book.html",
        "book",
        title=BOOK_PRODUCT["title"],
        meta=page_meta,
        structured_data=schemas,
    )


@app.route("/books/")
def books_catalog():
    return render_public_template("books_catalog.html", "books_catalog", books=COOKBOOKS, meta={"title": "All Books | JSM Cooperative", "description": "Explore fiction and MemoVela cookbooks from JSM Cooperative."})


@app.route("/cookbooks/")
def cookbook_catalog():
    return render_public_template("cookbook_catalog.html", "cookbook_catalog", books=COOKBOOKS, site_label="JSM Cooperative", site_kind="jsm", meta={"title": "Cookbook Collection | JSM Cooperative", "description": "Explore the MemoVela cookbook collection, published by JSM Cooperative in collaboration with Mindful Diabetes Inc."})


@app.route("/books/<slug>/")
def cookbook_detail(slug):
    item = next((book for book in COOKBOOKS if book["slug"] == slug), None)
    if not item:
        abort(404)
    return render_public_template(item["template"], "cookbook_detail", book=item, site_label="JSM Cooperative", site_kind="jsm", meta={"title": f"{item['title']} {item['edition']} Cookbook | JSM Cooperative", "description": item["subtitle"], "image": item["cover"]})


@app.route("/blogs")
def blogs():
    posts = get_posts()
    return render_public_template("blogs.html", "blogs", title="Blogs", posts=posts)


@app.route("/a-coruna/things-to-do")
def a_coruna_things_to_do():
    featured_posts = get_posts_by_slug(
        [
            "a-coruna-through-the-lens-tower-of-hercules",
            "a-coruna-through-the-lens-paseo-maritimo",
            "a-coruna-through-the-lens-maria-pita",
            "a-coruna-through-the-lens-ciudad-vieja",
            "a-coruna-through-the-lens-riazor",
            "a-coruna-through-the-lens-orzan",
            "a-coruna-through-the-lens-monte-de-san-pedro",
            "a-coruna-through-the-lens-after-dark",
            "a-coruna-through-the-lens-before-the-city-wakes",
            "a-coruna-through-the-lens-plaza-de-lugo-market-streets",
            "a-rainy-day-in-a-coruna-through-the-lens",
        ]
    )
    meta = {
        "canonical_url": absolute_url("/a-coruna/things-to-do"),
        "og_type": "website",
    }
    schemas = [
        get_webpage_schema(
            PAGE_META["a_coruna_things_to_do"]["title"],
            PAGE_META["a_coruna_things_to_do"]["description"],
            "/a-coruna/things-to-do",
        ),
        get_breadcrumb_schema(
            [
                {"name": "Home", "url": "/"},
                {"name": "Things to Do in A Coruña", "url": "/a-coruna/things-to-do"},
            ]
        ),
    ]
    return render_public_template(
        "a_coruna_things_to_do.html",
        "a_coruna_things_to_do",
        title="Things to Do in A Coruña",
        posts_by_slug=featured_posts,
        meta=meta,
        structured_data=schemas,
    )


@app.route("/a-coruna/literary-walking-tour")
def a_coruna_literary_walking_tour():
    route_posts = get_posts_by_slug(
        [
            "a-coruna-through-the-lens-maria-pita",
            "a-coruna-through-the-lens-ciudad-vieja",
            "a-coruna-through-the-lens-marina-glass-galleries",
            "a-coruna-through-the-lens-orzan",
            "a-coruna-through-the-lens-riazor",
            "a-coruna-through-the-lens-paseo-maritimo",
            "a-coruna-through-the-lens-tower-of-hercules",
        ]
    )
    meta = {
        "canonical_url": absolute_url("/a-coruna/literary-walking-tour"),
        "og_type": "website",
    }
    schemas = [
        get_webpage_schema(
            PAGE_META["a_coruna_literary_walking_tour"]["title"],
            PAGE_META["a_coruna_literary_walking_tour"]["description"],
            "/a-coruna/literary-walking-tour",
        ),
        get_breadcrumb_schema(
            [
                {"name": "Home", "url": "/"},
                {"name": "A Coruña Literary Walking Tour", "url": "/a-coruna/literary-walking-tour"},
            ]
        ),
    ]
    return render_public_template(
        "a_coruna_literary_walking_tour.html",
        "a_coruna_literary_walking_tour",
        title="A Coruña Literary Walking Tour",
        posts_by_slug=route_posts,
        meta=meta,
        structured_data=schemas,
    )


@app.route("/a-coruna/through-the-lens")
def a_coruna_through_the_lens():
    posts = get_through_the_lens_posts()
    meta = {
        "canonical_url": absolute_url("/a-coruna/through-the-lens"),
        "og_type": "website",
    }
    schemas = [
        get_webpage_schema(
            PAGE_META["a_coruna_through_the_lens"]["title"],
            PAGE_META["a_coruna_through_the_lens"]["description"],
            "/a-coruna/through-the-lens",
        ),
        get_breadcrumb_schema(
            [
                {"name": "Home", "url": "/"},
                {"name": THROUGH_THE_LENS_SERIES, "url": "/a-coruna/through-the-lens"},
            ]
        ),
    ]
    return render_public_template(
        "a_coruna_through_the_lens.html",
        "a_coruna_through_the_lens",
        title=THROUGH_THE_LENS_SERIES,
        posts=posts,
        meta=meta,
        structured_data=schemas,
    )


@app.route("/blogs/<slug>")
def blog_detail(slug):
    return render_blog_post(slug, canonical_prefix="/blogs")


@app.route("/blog/<slug>")
def blog_article(slug):
    return render_blog_post(slug, canonical_prefix="/blog")


def render_blog_post(slug, canonical_prefix="/blogs"):
    post = get_post(slug)

    if not post:
        abort(404)

    canonical_path = f"{canonical_prefix}/{post['slug']}"
    meta = {
        "title": post.get("seo_title") or post["title"],
        "description": post.get("meta_description") or post["excerpt"],
        "og_title": post.get("og_title") or post.get("seo_title") or post["title"],
        "og_description": post.get("og_description") or post.get("meta_description") or post["excerpt"],
        "canonical_url": absolute_url(canonical_path),
        "image": post["cover"].replace("/static/", "") if post["cover"].startswith("/static/") else "images/jsm-placeholder.svg",
    }
    schemas = [
        get_article_schema(post, canonical_path),
        get_breadcrumb_schema(
            [
                {"name": "Home", "url": "/"},
                {"name": "Blogs", "url": "/blogs"},
                {"name": post["title"], "url": canonical_path},
            ]
        )
    ]
    return render_public_template(
        "blog_detail.html",
        "blogs",
        title=post["title"],
        post=post,
        subscription_cta=blog_subscription_cta(post),
        meta=meta,
        structured_data=schemas,
    )


@app.route("/projects")
def projects():
    return render_public_template("projects.html", "projects", title="Community Projects")


@app.route("/donate")
def donate():
    return render_public_template("donate.html", "donate", title="Donate")


@app.route("/team")
def team():
    return render_public_template("team.html", "team", title="Our Team")


@app.route("/chapter-readings")
def chapter_readings():
    return render_public_template("chapter_readings.html", "chapter_readings", title="Chapter Readings")


@app.route("/novel-subscription")
def novel_subscription():
    return render_public_template("novel_subscription.html", "novel_subscription", title="Novel Subscription")


@app.route("/instagram")
def instagram():
    return render_public_template("social.html", "instagram", title="Instagram", platform="Instagram")


@app.route("/tiktok")
def tiktok():
    return render_public_template("social.html", "tiktok", title="TikTok", platform="TikTok")


@app.route("/youtube")
def youtube():
    return render_public_template("social.html", "youtube", title="YouTube", platform="YouTube")


@app.route("/contactus")
def contactus_alias():
    return redirect(url_for("contact"), code=301)


@app.route("/ns")
def novel_fundraiser_shortlink():
    return redirect(url_for("novel_subscription"), code=302)


@app.route("/privacy")
def privacy():
    return render_public_template("privacy.html", "privacy", title="Privacy Policy")


@app.route("/terms")
def terms():
    return render_public_template("terms.html", "terms", title="Terms / Disclaimer")


@app.route("/contact", methods=["GET", "POST"])
def contact():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        subject = request.form.get("subject", "").strip()
        message = request.form.get("message", "").strip()

        if not name or not email or not message:
            flash("Please include your name, email, and message.", "error")
            return redirect(url_for("contact"))

        mailto_url = build_mailto_url(name, email, subject, message)
        return redirect(mailto_url)

    return render_public_template("contact.html", "contact", title="Contact")


@app.route("/newsletter", methods=["GET", "POST"])
def newsletter_page():
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        first_name = request.form.get("first_name", "").strip()
        last_name = request.form.get("last_name", "").strip()
        phone = request.form.get("phone", "").strip()

        if not email:
            flash("Please enter your email address.", "error")
            return redirect(url_for("newsletter_page"))

        return render_mailchimp_forward_form(email, first_name, last_name, phone)

    return render_public_template("newsletter.html", "newsletter_page", title="Newsletter")


@app.route("/book/signed")
def book_signed():
    meta = {
        "canonical_url": absolute_url("/book/signed"),
        "image": SIGNED_BOOK_IMAGES["mockup"]["src"],
    }
    schemas = [
        get_book_schema(),
        get_signed_book_offer_schema(),
        get_breadcrumb_schema(
            [
                {"name": "Home", "url": "/"},
                {"name": BOOK_PRODUCT["title"], "url": "/book"},
                {"name": "Signed Copy", "url": "/book/signed"},
            ]
        ),
    ]
    return render_public_template(
        "book_signed.html",
        "book_signed",
        title="Signed Copy",
        meta=meta,
        structured_data=schemas,
    )


@app.route("/signed-copy")
def signed_copy_alias():
    return redirect(url_for("book_signed"), code=301)


def render_landing_page(key):
    landing = LANDING_PAGES[key]
    path = landing["path"]
    meta = landing["meta"].copy()
    meta.update(
        {
            "canonical_url": absolute_url(path),
            "image": BOOK_PRODUCT["cover"],
            "lang": landing["lang"],
            "hreflang": {
                "en": absolute_url("/book"),
                "es": absolute_url("/es/el-hombre-de-la-gorra"),
            },
        }
    )
    schemas = [
        get_book_schema(),
        get_breadcrumb_schema(
            [
                {"name": "Home", "url": "/"},
                {"name": BOOK_PRODUCT["title"], "url": "/book"},
                {"name": landing["meta"]["title"].split("|")[0].strip(), "url": path},
            ]
        ),
    ]
    primary_retailer_key = landing.get("primary_retailer", "amazon_us")
    primary_retailer = next(
        (retailer for retailer in BOOK_RETAILERS if retailer["key"] == primary_retailer_key),
        BOOK_RETAILERS[1],
    )
    return render_template(
        "book_landing.html",
        title=landing["meta"]["title"].split("|")[0].strip(),
        page_meta=build_page_meta(key, path=path, overrides=meta),
        structured_data=schemas,
        landing=landing,
        primary_retailer=primary_retailer,
        page_lang=landing["lang"],
        reduced_nav=True,
    )


@app.route("/mystery-book-spain")
def mystery_book_spain():
    return render_landing_page("mystery_book_spain")


@app.route("/book-that-gives-back")
def book_that_gives_back():
    return render_landing_page("book_that_gives_back")


@app.route("/free-book-preview")
def free_book_preview():
    return render_landing_page("free_book_preview")


@app.route("/es/el-hombre-de-la-gorra")
def spanish_ballcap():
    return render_landing_page("spanish_ballcap")


def append_jsonl(path, record):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")


def utc_now():
    return datetime.now(timezone.utc)


def google_ads_conversion_time(dt):
    timestamp = dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S%z")
    return f"{timestamp[:-2]}:{timestamp[-2:]}"


def path_from_url(value):
    if not value:
        return ""
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    if not parts.scheme and not parts.netloc:
        return value if value.startswith("/") else f"/{value}"
    return urlunsplit(("", "", parts.path or "/", parts.query, ""))


def read_latest_checkout_attribution(checkout_id):
    if not checkout_id:
        return None

    path = Path(app.config["BOOK_DIRECT_CHECKOUT_ATTRIBUTION_LOG"])
    if not path.exists():
        return None

    found = None
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("checkout_id") == checkout_id:
                found = record
    return found


def purchase_transaction_key(record):
    return (
        (record.get("capture_id") or "").strip()
        or (record.get("resource_id") or "").strip()
        or (record.get("order_id") or "").strip()
        or (record.get("event_id") or "").strip()
        or (record.get("checkout_id") or "").strip()
    )


def read_existing_verified_purchase(record):
    key = purchase_transaction_key(record)
    if not key:
        return None

    path = Path(app.config["PAYPAL_VERIFIED_PURCHASE_LOG"])
    if not path.exists():
        return None

    found = None
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                existing = json.loads(line)
            except json.JSONDecodeError:
                continue
            existing_keys = {
                existing.get("capture_id", ""),
                existing.get("resource_id", ""),
                existing.get("order_id", ""),
                existing.get("event_id", ""),
                existing.get("checkout_id", ""),
            }
            if key in existing_keys:
                found = existing
    return found


def google_data_manager_upload_succeeded(transaction_id):
    if not transaction_id:
        return False

    path = Path(app.config["GOOGLE_ADS_OFFLINE_CONVERSION_LOG"])
    if not path.exists():
        return False

    success_statuses = {"uploaded", "validated"}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if (
                record.get("event_name") == "signed_book_purchase_datamanager"
                and record.get("transaction_id") == transaction_id
                and record.get("status") in success_statuses
            ):
                return True
    return False


def google_ads_conversion_action_resource(event_name):
    customer_id = app.config["GOOGLE_ADS_CUSTOMER_ID"]
    if event_name == "paypal_checkout_started":
        resource = app.config["GOOGLE_ADS_PAYPAL_CHECKOUT_STARTED_CONVERSION_ACTION_RESOURCE"]
        action_id = app.config["GOOGLE_ADS_PAYPAL_CHECKOUT_STARTED_CONVERSION_ACTION_ID"]
    elif event_name == "paypal_payment_completed":
        resource = app.config["GOOGLE_ADS_PAYPAL_PURCHASE_CONVERSION_ACTION_RESOURCE"]
        action_id = app.config["GOOGLE_ADS_PAYPAL_PURCHASE_CONVERSION_ACTION_ID"]
    else:
        return ""

    if resource:
        return resource
    if customer_id and action_id:
        return f"customers/{customer_id}/conversionActions/{action_id}"
    return ""


def google_ads_click_id(record):
    for field in ("gclid", "gbraid", "wbraid"):
        value = (record.get(field) or "").strip()
        if value:
            return field, value
    return "", ""


def load_google_ads_client_from_env():
    required = {
        "developer_token": os.getenv("GOOGLE_ADS_DEVELOPER_TOKEN", "").strip(),
        "client_id": os.getenv("GOOGLE_ADS_CLIENT_ID", "").strip(),
        "client_secret": os.getenv("GOOGLE_ADS_CLIENT_SECRET", "").strip(),
        "refresh_token": os.getenv("GOOGLE_ADS_REFRESH_TOKEN", "").strip(),
    }
    missing = [key for key, value in required.items() if not value]
    if missing:
        raise RuntimeError(f"Missing Google Ads API config: {', '.join(missing)}")

    config = {**required, "use_proto_plus": True}
    login_customer_id = re.sub(r"\D", "", os.getenv("GOOGLE_ADS_LOGIN_CUSTOMER_ID", ""))
    if login_customer_id:
        config["login_customer_id"] = login_customer_id

    from google.ads.googleads.client import GoogleAdsClient

    return GoogleAdsClient.load_from_dict(config)


def upload_google_ads_click_conversion(event_name, record):
    click_field, click_value = google_ads_click_id(record)
    customer_id = app.config["GOOGLE_ADS_CUSTOMER_ID"]
    conversion_action = google_ads_conversion_action_resource(event_name)

    upload_record = {
        "attempted_at": utc_now().isoformat(timespec="seconds").replace("+00:00", "Z"),
        "event_name": event_name,
        "checkout_id": record.get("checkout_id", ""),
        "order_id": record.get("order_id", record.get("checkout_id", "")),
        "click_id_type": click_field,
        "conversion_action": conversion_action,
        "status": "skipped",
    }

    if not customer_id or not conversion_action or not click_field:
        upload_record["reason"] = "missing_google_ads_config_or_click_id"
        append_jsonl(app.config["GOOGLE_ADS_OFFLINE_CONVERSION_LOG"], upload_record)
        return upload_record

    try:
        client = load_google_ads_client_from_env()
        conversion_upload_service = client.get_service("ConversionUploadService")
        click_conversion = client.get_type("ClickConversion")
        setattr(click_conversion, click_field, click_value)
        click_conversion.conversion_action = conversion_action
        click_conversion.conversion_date_time = record["conversion_date_time"]
        click_conversion.conversion_value = float(record.get("value") or 0)
        click_conversion.currency_code = record.get("currency") or app.config["BOOK_DIRECT_PRICE_CURRENCY"]
        if upload_record["order_id"]:
            click_conversion.order_id = upload_record["order_id"]

        request_obj = client.get_type("UploadClickConversionsRequest")
        request_obj.customer_id = customer_id
        request_obj.conversions.append(click_conversion)
        request_obj.partial_failure = True
        response = conversion_upload_service.upload_click_conversions(request=request_obj)

        upload_record["status"] = "uploaded"
        upload_record["job_id"] = str(response.job_id)
        if response.partial_failure_error and response.partial_failure_error.message:
            upload_record["status"] = "partial_failure"
            upload_record["reason"] = response.partial_failure_error.message
    except Exception as error:
        upload_record["status"] = "failed"
        upload_record["reason"] = f"{type(error).__name__}: {error}"

    append_jsonl(app.config["GOOGLE_ADS_OFFLINE_CONVERSION_LOG"], upload_record)
    return upload_record


def upload_data_manager_signed_book_purchase(record):
    transaction_id = data_manager.purchase_transaction_id(record)
    upload_record = {
        "attempted_at": utc_now().isoformat(timespec="seconds").replace("+00:00", "Z"),
        "event_name": "signed_book_purchase_datamanager",
        "checkout_id": record.get("checkout_id", ""),
        "order_id": record.get("order_id", ""),
        "capture_id": record.get("capture_id", ""),
        "transaction_id": transaction_id,
        "status": "skipped",
        "validate_only": data_manager.validate_only_from_config(app.config),
    }

    if google_data_manager_upload_succeeded(transaction_id):
        upload_record["reason"] = "already_sent"
        append_jsonl(app.config["GOOGLE_ADS_OFFLINE_CONVERSION_LOG"], upload_record)
        return upload_record

    try:
        result = data_manager.ingest_purchase(record, app.config)
        upload_record.update(result.as_record())
    except data_manager.DataManagerConfigError as error:
        upload_record["reason"] = "configuration_missing"
        upload_record["message"] = str(error)
    except Exception as error:
        upload_record["status"] = "failed"
        upload_record["reason"] = "unexpected_error"
        upload_record["message"] = f"{type(error).__name__}: {error}"

    append_jsonl(app.config["GOOGLE_ADS_OFFLINE_CONVERSION_LOG"], upload_record)
    return upload_record


def paypal_access_token():
    client_id = app.config["PAYPAL_CLIENT_ID"]
    client_secret = app.config["PAYPAL_CLIENT_SECRET"]
    if not client_id or not client_secret:
        raise RuntimeError("PayPal API credentials are not configured.")

    credentials = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")
    request_body = urlencode({"grant_type": "client_credentials"}).encode("utf-8")
    token_request = Request(
        f"{app.config['PAYPAL_API_BASE_URL']}/v1/oauth2/token",
        data=request_body,
        headers={
            "Authorization": f"Basic {credentials}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )

    with urlopen(token_request, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))

    token = payload.get("access_token")
    if not token:
        raise RuntimeError("PayPal did not return an access token.")
    return token


def verify_paypal_webhook_signature(event_payload):
    webhook_id = app.config["PAYPAL_WEBHOOK_ID"]
    if not webhook_id:
        return False, "missing_webhook_id"

    verification_payload = {
        "auth_algo": request.headers.get("PAYPAL-AUTH-ALGO", ""),
        "cert_url": request.headers.get("PAYPAL-CERT-URL", ""),
        "transmission_id": request.headers.get("PAYPAL-TRANSMISSION-ID", ""),
        "transmission_sig": request.headers.get("PAYPAL-TRANSMISSION-SIG", ""),
        "transmission_time": request.headers.get("PAYPAL-TRANSMISSION-TIME", ""),
        "webhook_id": webhook_id,
        "webhook_event": event_payload,
    }

    token = paypal_access_token()
    verify_request = Request(
        f"{app.config['PAYPAL_API_BASE_URL']}/v1/notifications/verify-webhook-signature",
        data=json.dumps(verification_payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    with urlopen(verify_request, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))

    status = payload.get("verification_status", "")
    return status == "SUCCESS", status or "unknown"


def first_nested_value(value, keys):
    if isinstance(value, dict):
        for key in keys:
            item = value.get(key)
            if item:
                return item
        for item in value.values():
            found = first_nested_value(item, keys)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = first_nested_value(item, keys)
            if found:
                return found
    return ""


def extract_paypal_payment_record(event_payload, verified):
    resource = event_payload.get("resource") or {}
    amount = resource.get("amount") or resource.get("seller_receivable_breakdown", {}).get("gross_amount") or {}
    related_ids = resource.get("supplementary_data", {}).get("related_ids", {})
    capture_id = resource.get("id", "")
    paypal_order_id = related_ids.get("order_id") or resource.get("order_id", "")
    checkout_id = (
        resource.get("custom_id")
        or resource.get("invoice_id")
        or first_nested_value(resource, {"custom_id", "invoice_id", "custom", "invoice"})
    )

    return {
        "received_at": utc_now().isoformat(timespec="seconds").replace("+00:00", "Z"),
        "verified": verified,
        "event_id": event_payload.get("id", ""),
        "event_type": event_payload.get("event_type", ""),
        "event_create_time": event_payload.get("create_time", ""),
        "resource_id": resource.get("id", ""),
        "capture_id": capture_id,
        "paypal_order_id": paypal_order_id,
        "resource_status": resource.get("status", ""),
        "invoice_id": resource.get("invoice_id", ""),
        "custom_id": resource.get("custom_id", ""),
        "checkout_id": checkout_id,
        "currency": amount.get("currency_code", app.config["BOOK_DIRECT_PRICE_CURRENCY"]),
        "value": amount.get("value", app.config["BOOK_DIRECT_PRICE_AMOUNT"]),
    }


@app.route("/paypal/webhook", methods=["POST"])
def paypal_webhook():
    event_payload = request.get_json(silent=True)
    if not isinstance(event_payload, dict):
        return jsonify({"status": "ignored", "reason": "invalid_json"}), 400

    verified = False
    verification_status = "not_checked"
    try:
        verified, verification_status = verify_paypal_webhook_signature(event_payload)
    except (RuntimeError, HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as error:
        verification_status = f"verification_error:{type(error).__name__}"

    record = extract_paypal_payment_record(event_payload, verified)
    record["verification_status"] = verification_status
    append_jsonl(app.config["PAYPAL_WEBHOOK_EVENT_LOG"], record)

    if verified and event_payload.get("event_type") == "PAYMENT.CAPTURE.COMPLETED":
        checkout_id = record.get("checkout_id") or record.get("custom_id") or record.get("invoice_id") or ""
        checkout_record = read_latest_checkout_attribution(checkout_id)
        purchase_record = {
            **(checkout_record or {}),
            **record,
            "checkout_id": checkout_id,
            "order_id": record.get("paypal_order_id") or record.get("resource_id") or record.get("event_id") or checkout_id,
            "event_name": "paypal_payment_completed",
            "completed_at": record.get("event_create_time") or utc_now().isoformat(timespec="seconds").replace("+00:00", "Z"),
            "conversion_date_time": google_ads_conversion_time(utc_now()),
        }
        existing_purchase = read_existing_verified_purchase(purchase_record)
        is_duplicate_purchase = bool(existing_purchase)
        if existing_purchase:
            purchase_record = {**existing_purchase, **purchase_record}
        else:
            append_jsonl(app.config["PAYPAL_VERIFIED_PURCHASE_LOG"], purchase_record)
            try:
                analytics.analytics_store(app.config).store_event(
                    {
                        "event_id": f"paypal:{purchase_record.get('capture_id') or purchase_record.get('order_id') or purchase_record.get('event_id') or uuid.uuid4().hex}",
                        "schema_version": 1,
                        "event_name": "verified_direct_purchase_completed",
                        "event_category": "sales",
                        "occurred_at": utc_now().isoformat(timespec="seconds").replace("+00:00", "Z"),
                        "client_occurred_at": "",
                        "page_path": purchase_record.get("page_path", ""),
                        "page_title": "Verified signed-copy purchase",
                        "landing_page": purchase_record.get("landing_page", ""),
                        "content_id": "",
                        "content_type": "book",
                        "article_slug": "",
                        "series": "",
                        "element_id": "",
                        "element_label": "PayPal webhook",
                        "element_type": "server",
                        "element_position": "paypal_webhook",
                        "destination_url": "",
                        "destination_domain": "",
                        "referrer_url": "",
                        "referrer_domain": "",
                        "source": purchase_record.get("utm_source", ""),
                        "medium": purchase_record.get("utm_medium", ""),
                        "campaign": purchase_record.get("utm_campaign", ""),
                        "term": purchase_record.get("utm_term", ""),
                        "campaign_content": purchase_record.get("utm_content", ""),
                        "gclid": purchase_record.get("gclid", ""),
                        "gbraid": purchase_record.get("gbraid", ""),
                        "wbraid": purchase_record.get("wbraid", ""),
                        "anonymous_session_id": purchase_record.get("anonymous_session_id", ""),
                        "device_category": "",
                        "environment": analytics.analytics_environment(app.config),
                        "metadata": {
                            "checkout_id": purchase_record.get("checkout_id", ""),
                            "order_id": purchase_record.get("order_id", ""),
                            "capture_id": purchase_record.get("capture_id", ""),
                            "paypal_order_id": purchase_record.get("paypal_order_id", ""),
                            "value": purchase_record.get("value", ""),
                            "currency": purchase_record.get("currency", ""),
                        },
                    }
                )
            except Exception:
                pass
        upload_data_manager_signed_book_purchase(purchase_record)
        if app.config.get("GOOGLE_ADS_LEGACY_PURCHASE_UPLOAD_ENABLED") and not is_duplicate_purchase:
            upload_google_ads_click_conversion("paypal_payment_completed", purchase_record)

    return jsonify({"status": "received", "verified": verified}), 200


@app.route("/book/checkout/start")
def direct_book_checkout():
    checkout_url = app.config["BOOK_DIRECT_CHECKOUT_URL"]

    if not checkout_url:
        if request.args.get("format") == "json":
            return jsonify({"status": "error", "reason": "checkout_not_configured"}), 503
        flash("Direct book checkout is not configured yet. Please choose a retailer option.", "info")
        return redirect(url_for("book_signed"))

    checkout_id = uuid.uuid4().hex
    checkout_started_at = utc_now()
    conversion_time = google_ads_conversion_time(checkout_started_at)
    attribution_fields = ["utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "gclid", "gbraid", "wbraid"]
    attribution = {
        key: request.args.get(key)
        for key in attribution_fields
        if request.args.get(key)
    }
    landing_page = path_from_url(request.args.get("landing_page") or request.args.get("page_path") or request.referrer or "")
    checkout_record = {
        "checkout_id": checkout_id,
        "order_id": f"paypal-checkout-{checkout_id}",
        "event_name": "paypal_checkout_started",
        "checkout_started_at": checkout_started_at.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "conversion_date_time": conversion_time,
        "value": app.config["BOOK_DIRECT_PRICE_AMOUNT"],
        "currency": app.config["BOOK_DIRECT_PRICE_CURRENCY"],
        "landing_page": landing_page,
        "page_path": landing_page,
        **{key: "" for key in attribution_fields},
        **attribution,
    }
    append_jsonl(app.config["BOOK_DIRECT_CHECKOUT_ATTRIBUTION_LOG"], checkout_record)
    upload_google_ads_click_conversion("paypal_checkout_started", checkout_record)

    parsed = urlsplit(checkout_url)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query.update(attribution)
    if landing_page:
        query["landing_page"] = landing_page
    query.update(
        {
            "custom": checkout_id,
            "custom_id": checkout_id,
            "invoice": checkout_id,
            "invoice_id": checkout_id,
        }
    )
    checkout_url = urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            urlencode(query),
            parsed.fragment,
        )
    )

    if request.args.get("format") == "json":
        return jsonify(
            {
                "status": "ready",
                "checkout_id": checkout_id,
                "checkout_url": checkout_url,
                "landing_page": landing_page,
            }
        )

    return redirect(checkout_url, code=302)


@app.route("/book/checkout/success")
@app.route("/book/signed/thank-you")
def direct_book_checkout_success():
    meta = {
        "title": "Thank You for Returning from PayPal",
        "description": "Thank you for returning from PayPal after ordering The Man in the Ball Cap signed copy.",
    }
    return render_public_template(
        "checkout_success.html",
        "checkout_success",
        title="Thank You",
        meta=meta,
    )


@app.route("/book/checkout/cancel")
def direct_book_checkout_cancel():
    meta = {
        "title": "Your Checkout Was Not Completed",
        "description": "Return to the signed-copy page, try PayPal checkout again, or read a free preview.",
        "canonical_url": absolute_url("/book/checkout/cancel"),
        "image": SIGNED_BOOK_IMAGES["mockup"]["src"],
    }
    return render_public_template(
        "checkout_cancel.html",
        "checkout_cancel",
        title="Checkout Not Completed",
        meta=meta,
    )


@app.route("/robots.txt")
def robots_txt():
    lines = [
        "User-agent: *",
        "Allow: /",
        "Disallow: /admin",
        "Disallow: /admin/",
        "Disallow: /api/",
        f"Sitemap: {absolute_url('/sitemap.xml')}",
    ]
    return Response("\n".join(lines) + "\n", mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap_xml():
    entries = []

    for endpoint, values in public_sitemap_routes():
        entries.append(
            {
                "loc": absolute_url(url_for(endpoint, **values)),
                "lastmod": datetime.utcnow().date().isoformat(),
            }
        )

    xml = render_template("sitemap.xml", entries=entries)
    return Response(xml, mimetype="application/xml")


@app.route("/api/health")
def api_health():
    return jsonify(
        {
            "status": "ok",
            "site": app.config["SITE_NAME"],
            "database": "disabled",
            "mailchimp_configured": bool(app.config["MAILCHIMP_ACTION_URL"]),
        }
    )


@app.route("/api/newsletter", methods=["POST"])
def api_newsletter():
    data = request.get_json(silent=True) or request.form

    email = (data.get("email") or "").strip()
    first_name = (data.get("first_name") or "").strip()
    last_name = (data.get("last_name") or "").strip()
    phone = (data.get("phone") or "").strip()

    if not email:
        return jsonify({"ok": False, "error": "Email is required."}), 400

    if not app.config["MAILCHIMP_ACTION_URL"]:
        return jsonify(
            {
                "ok": False,
                "error": "MAILCHIMP_ACTION_URL is not configured.",
            }
        ), 503

    try:
        submit_to_mailchimp(email, first_name, last_name, phone)
        try:
            analytics.analytics_store(app.config).store_event(
                {
                    "event_id": f"server:newsletter:{uuid.uuid4().hex}",
                    "schema_version": 1,
                    "event_name": "newsletter_signup",
                    "event_category": "newsletter",
                    "occurred_at": utc_now().isoformat(timespec="seconds").replace("+00:00", "Z"),
                    "client_occurred_at": "",
                    "page_path": "/newsletter",
                    "page_title": "Newsletter",
                    "landing_page": "/newsletter",
                    "content_id": "",
                    "content_type": "",
                    "article_slug": "",
                    "series": "",
                    "element_id": "",
                    "element_label": "Mailchimp signup",
                    "element_type": "server",
                    "element_position": "api_newsletter",
                    "destination_url": "",
                    "destination_domain": "",
                    "referrer_url": "",
                    "referrer_domain": "",
                    "source": "",
                    "medium": "",
                    "campaign": "",
                    "term": "",
                    "campaign_content": "",
                    "gclid": "",
                    "gbraid": "",
                    "wbraid": "",
                    "anonymous_session_id": "",
                    "device_category": "",
                    "environment": analytics.analytics_environment(app.config),
                    "metadata": {"status": "mailchimp_submitted"},
                }
            )
        except Exception:
            pass
        return jsonify({"ok": True, "message": "Submitted to Mailchimp."})

    except (HTTPError, URLError, TimeoutError, RuntimeError) as exc:
        return jsonify(
            {
                "ok": False,
                "error": "Mailchimp submission failed.",
                "detail": str(exc),
            }
        ), 502


@app.route("/admin", methods=["GET"])
@login_required
def admin_dashboard():
    admin_user = os.getenv("ADMIN_USERNAME", "admin")
    session["admin_dashboard_previous_visit"] = previous_admin_dashboard_visit(app.config, admin_user)
    record_admin_dashboard_visit(app.config, admin_user)
    cached = read_dashboard_cache(app.config, request.args, allow_stale=True)
    if not cached:
        enqueue_dashboard_refresh(app.config, request.args)
        return render_template("admin/dashboard_loading.html", title="Command Center", dashboard_args=dict(request.args))
    if not cached["fresh"]:
        enqueue_dashboard_refresh(app.config, request.args)
    dashboard = cached["dashboard"]
    dashboard["cache_created_at"] = cached["created_at"]
    return render_template("admin/dashboard.html", title="Command Center", dashboard=dashboard, admin_user=admin_user)


@app.route('/admin/orders/', methods=['GET', 'POST'])
@login_required
def admin_orders():
    token = os.getenv('COMMERCE_BRIDGE_TOKEN', '')
    if not re.fullmatch(r'[a-f0-9]{64}', token) or not os.getenv('ADMIN_EMAIL') or not app.config['SESSION_COOKIE_SECURE']:
        return render_template('admin/orders_unavailable.html'), 503
    endpoint = 'https://randy.rove-vernier.ts.net/cookbook-order/internal/commerce/orders/'
    headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/json'}
    if request.method == 'POST':
        validate_admin_csrf()
        action = request.form.get('action', '')
        if action not in ('ship', 'refund', 'partial_refund', 'reconcile', 'check_refund', 'state_pause'):
            abort(400)
        fields = ('action', 'order_id', 'carrier', 'tracking', 'merchandise_cents', 'shipping_cents', 'tax_cents', 'request_key', 'state', 'paused')
        payload = {key: request.form[key] for key in fields if key in request.form}
        try:
            remote = requests.post(endpoint, headers=headers, json=payload, timeout=65, allow_redirects=False)
            if remote.status_code != 200:
                flash('The request could not be confirmed. Check PayPal and the order before retrying.', 'error')
            else:
                for category, message in remote.json().get('messages', []):
                    flash(message, category)
        except (requests.RequestException, ValueError, TypeError):
            flash('The result is uncertain. Check PayPal and the order before retrying.', 'error')
        return redirect(url_for('admin_orders'))
    try:
        filters = {key: request.args.get(key, '').strip()[:200] for key in ('search', 'state', 'queue', 'status')}
        filters['page'] = max(1, request.args.get('page', 1, type=int) or 1)
        try:
            remote = requests.get(endpoint, headers=headers, params=filters, timeout=15, allow_redirects=False)
        except (requests.ConnectionError, requests.Timeout) as exc:
            app.logger.warning('Orders service read failed (%s); retrying once', type(exc).__name__)
            remote = requests.get(endpoint, headers=headers, params=filters, timeout=15, allow_redirects=False)
        if remote.status_code != 200:
            app.logger.warning('Orders service returned HTTP %s', remote.status_code)
            raise ValueError('Commerce service unavailable')
        data = remote.json()
        orders = data['orders']
        if not isinstance(orders, list):
            raise ValueError('Invalid orders response')
        from orders_dashboard import summarize_orders, order_queue, order_state
        response = app.make_response(render_template('admin/orders.html', orders=orders,
            inventory=data['inventory'], nexus=data.get('nexus', []), refund_keys={o['id']: uuid.uuid4().hex for o in orders},
            overview=data.get('overview', summarize_orders(orders)), order_queue=order_queue, order_state=order_state,
            pagination=data.get('pagination', {'page': 1, 'pages': 1, 'total': len(orders), 'per_page': 25}),
            statuses=data.get('statuses', sorted({o['status'] for o in orders})), filters=filters, full_history='pagination' in data))
        response.headers['Cache-Control'] = 'no-store'
        return response
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        app.logger.warning('Orders page unavailable (%s)', type(exc).__name__)
        return render_template('admin/orders_unavailable.html'), 503


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == 'GET' and request.args.get('restart') == '1':
        session.pop('admin_login_challenge', None)
        return redirect(url_for('admin_login'))
    if request.method == "POST":
        production = app.config.get("COOKBOOK_PREORDER_MODE") == "production"
        bridge_token = os.getenv('COMMERCE_BRIDGE_TOKEN', '')
        if bridge_token and not production:
            validate_admin_csrf()
            if not re.fullmatch(r'[a-f0-9]{64}', bridge_token) or not app.config['SESSION_COOKIE_SECURE']:
                abort(503)
            try:
                throttle = requests.post('https://randy.rove-vernier.ts.net/cookbook-order/internal/commerce/login-attempt/',
                    headers={'Authorization': 'Bearer ' + bridge_token}, timeout=10, allow_redirects=False)
                if throttle.status_code == 429:
                    abort(429)
                if throttle.status_code != 204:
                    abort(503)
            except requests.RequestException:
                abort(503)
            bridge_headers = {'Authorization': 'Bearer ' + bridge_token}
            bridge_url = 'https://randy.rove-vernier.ts.net/cookbook-order/internal/commerce/login-code/'
            challenge = session.get('admin_login_challenge', '')
            if challenge:
                code = request.form.get('login_code', '')
                if not re.fullmatch(r'[0-9]{6}', code):
                    flash('Enter the six-digit code.', 'error')
                    return render_template('admin/login.html', title='Admin Login', require_code=True)
                digest = hmac.new(bridge_token.encode(), (challenge + ':' + code).encode(), 'sha256').hexdigest()
                try:
                    verified = requests.post(bridge_url, headers=bridge_headers, json={'action': 'verify', 'id': challenge, 'digest': digest}, timeout=10, allow_redirects=False)
                except requests.RequestException:
                    abort(503)
                if verified.status_code == 401:
                    flash('The code is invalid or has expired. Start again if needed.', 'error')
                    return render_template('admin/login.html', title='Admin Login', require_code=True)
                if verified.status_code != 204:
                    abort(503)
                session.clear()
                session['admin_logged_in'] = True
                session['admin_mfa_verified'] = True
                return redirect(url_for('admin_dashboard'))
            recipient = os.getenv('ADMIN_EMAIL', '').strip()
            if not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+', recipient):
                abort(503)
            submitted_email = request.form.get('admin_email', '').strip()
            if not hmac.compare_digest(submitted_email.casefold().encode(), recipient.casefold().encode()):
                session.clear()
                session['admin_login_challenge'] = secrets.token_hex(32)
                flash('If that email is authorized, a six-digit code has been sent.', 'success')
                return redirect(url_for('admin_login'))
            code = f'{secrets.randbelow(1000000):06d}'
            challenge = secrets.token_hex(32)
            digest = hmac.new(bridge_token.encode(), (challenge + ':' + code).encode(), 'sha256').hexdigest()
            try:
                created = requests.post(bridge_url, headers=bridge_headers, json={'action': 'create', 'id': challenge, 'digest': digest}, timeout=10, allow_redirects=False)
                if created.status_code != 204:
                    abort(503)
                message = EmailMessage()
                message['Subject'] = 'Your JSM admin sign-in code'
                message['From'] = os.environ['COMMERCE_MAIL_FROM']
                message['To'] = recipient
                message.set_content('Your JSM admin sign-in code is ' + code + '. It expires in five minutes. If you did not request it, ignore this message.')
                with smtplib.SMTP(os.environ['COMMERCE_SMTP_HOST'], int(os.environ['COMMERCE_SMTP_PORT']), timeout=15) as smtp:
                    smtp.ehlo(); smtp.starttls(context=ssl.create_default_context()); smtp.ehlo()
                    smtp.login(os.environ['COMMERCE_SMTP_USERNAME'], os.environ['COMMERCE_SMTP_PASSWORD'])
                    smtp.send_message(message)
            except (requests.RequestException, OSError, ValueError, KeyError, smtplib.SMTPException):
                abort(503)
            session.clear()
            session['admin_login_challenge'] = challenge
            flash('If that email is authorized, a six-digit code has been sent.', 'success')
            return redirect(url_for('admin_login'))
        if production:
            expected_csrf=session.get("admin_csrf_token", "")
            supplied_csrf=request.form.get("csrf_token", "")
            if not expected_csrf or not supplied_csrf or not hmac.compare_digest(expected_csrf.encode(), supplied_csrf.encode()): abort(400)
            database=app.config.get("JSM_COMMERCE_DB_PATH", "")
            if not os.path.isabs(database) or not os.path.isfile(database): abort(503)
            try:
                from contextlib import closing
                from deploy.randy_jsmcoop.cookbook_inventory import connect
                with closing(connect(database)) as db:
                    db.execute("BEGIN IMMEDIATE")
                    cutoff=int(time.time())-300
                    db.execute("DELETE FROM admin_login_attempts WHERE attempted_at < ?", (cutoff,))
                    attempts=db.execute("SELECT count(*) FROM admin_login_attempts").fetchone()[0]
                    if attempts >= 10:
                        db.commit(); abort(429)
                    db.execute("INSERT INTO admin_login_attempts(attempted_at) VALUES (?)", (int(time.time()),))
                    db.commit()
            except sqlite3.Error:
                app.logger.warning("Production admin login throttle unavailable")
                abort(503)
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        expected_user = os.getenv("ADMIN_USERNAME", "admin")
        expected_pass = os.getenv("ADMIN_PASSWORD", "change-this-password")
        valid = (hmac.compare_digest(username.encode(), expected_user.encode()) and
                 hmac.compare_digest(password.encode(), expected_pass.encode()))
        if production and (expected_pass == 'change-this-password' or not app.secret_key or app.secret_key == 'dev-change-me'):
            valid = False
        if valid:
            if production or bridge_token: session.clear()
            session["admin_logged_in"] = True
            flash("Welcome back.", "success")
            return redirect(url_for("admin_dashboard"))
        flash("Invalid login.", "error")

    return render_template("admin/login.html", title="Admin Login", require_code=bool(session.get('admin_login_challenge')),
        require_email=bool(os.getenv('COMMERCE_BRIDGE_TOKEN') and app.config.get('COOKBOOK_PREORDER_MODE') != 'production'))

@app.route("/admin/media/upload", methods=["POST"])
@login_required
def admin_media_upload():
    validate_admin_csrf()
    uploaded_file = request.files.get("media")
    requested_filename = request.form.get("filename", "").strip()
    alt_text = request.form.get("alt_text", "").strip()

    if not uploaded_file or not uploaded_file.filename:
        return jsonify(
            {
                "ok": False,
                "error": "Please choose an image or video file first.",
            }
        ), 400

    safe_filename, ext = build_safe_upload_filename(
        uploaded_file.filename,
        requested_filename,
    )

    if not safe_filename or not ext:
        return jsonify(
            {
                "ok": False,
                "error": "Invalid filename.",
            }
        ), 400

    if ext in ALLOWED_IMAGE_EXTENSIONS:
        upload_dir = app.config["BLOG_IMAGE_UPLOAD_DIR"]
        url_prefix = app.config["BLOG_IMAGE_URL_PREFIX"]
        media_type = "image"

    elif ext in ALLOWED_VIDEO_EXTENSIONS:
        upload_dir = app.config["BLOG_VIDEO_UPLOAD_DIR"]
        url_prefix = app.config["BLOG_VIDEO_URL_PREFIX"]
        media_type = "video"

    else:
        return jsonify(
            {
                "ok": False,
                "error": "Unsupported file type. Please upload an image or video.",
            }
        ), 400

    target_path = make_unique_path(upload_dir, safe_filename)
    uploaded_file.save(target_path)

    media_url = url_for(
        "static",
        filename=f"{url_prefix}/{target_path.name}",
    )

    clean_alt = alt_text or target_path.stem.replace("-", " ").replace("_", " ").title()

    if media_type == "image":
        embed_code = f"![{clean_alt}]({media_url})"

    else:
        mime_type = mimetypes.guess_type(str(target_path))[0] or "video/mp4"

        embed_code = f"""<video class="blog-video" controls preload="metadata">
  <source src="{media_url}" type="{mime_type}">
  Your browser does not support the video tag.
</video>"""

    return jsonify(
        {
            "ok": True,
            "media_type": media_type,
            "filename": target_path.name,
            "url": media_url,
            "embed_code": embed_code,
        }
    )


@app.route("/admin/logout")
def admin_logout():
    session.clear()
    flash("Logged out.", "info")
    return redirect(url_for("home"))


@app.route("/admin/blog/new", methods=["GET", "POST"])
@login_required
def admin_blog_new():
    if request.method == "POST":
        validate_admin_csrf()
        title = request.form.get("title", "").strip()
        slug = slugify(request.form.get("slug", "").strip() or title)
        excerpt = request.form.get("excerpt", "").strip()
        tags = request.form.get("tags", "").strip()
        body = request.form.get("body", "").strip()
        author = request.form.get("author", "JSM Cooperative").strip()
        series = request.form.get("series", "").strip() or infer_blog_series(tags)
        series_line = f"series: {series}\n" if series else ""

        if not title or not slug or not body:
            flash("Title, slug, and body are required.", "error")
            return redirect(url_for("admin_blog_new"))

        path = BLOG_DIR / f"{slug}.md"

        if path.exists():
            flash("A blog post with that slug already exists.", "error")
            return redirect(url_for("admin_blog_new"))

        content = f"""---
title: {title}
date: {datetime.utcnow().date().isoformat()}
author: {author}
excerpt: {excerpt}
cover: /static/images/jsm-placeholder.svg
tags: {tags}
{series_line}---

{body}
"""

        path.write_text(content, encoding="utf-8")

        flash("Blog post created.", "success")
        return redirect(url_for("blog_detail", slug=slug))

    return render_template("admin/blog_form.html", title="New Blog Post", post=None)


@app.route("/admin/blog/<slug>/edit", methods=["GET", "POST"])
@login_required
def admin_blog_edit(slug):
    post = get_post(slug)

    if not post:
        abort(404)

    if request.method == "POST":
        validate_admin_csrf()
        title = request.form.get("title", "").strip()
        excerpt = request.form.get("excerpt", "").strip()
        tags = request.form.get("tags", "").strip()
        body = request.form.get("body", "").strip()
        author = request.form.get("author", "JSM Cooperative").strip()
        series = request.form.get("series", "").strip() or infer_blog_series(tags, post.get("series", ""))
        series_line = f"series: {series}\n" if series else ""

        content = f"""---
title: {title}
date: {post['date']}
author: {author}
excerpt: {excerpt}
cover: {post['cover']}
tags: {tags}
{series_line}---

{body}
"""

        save_blog_revision(post, actor=os.getenv("ADMIN_USERNAME", "admin"))
        post["path"].write_text(content, encoding="utf-8")

        flash("Blog post updated.", "success")
        return redirect(url_for("blog_detail", slug=slug))

    return render_template("admin/blog_form.html", title="Edit Blog Post", post=post)


@app.route("/admin/analytics")
@login_required
def admin_analytics():
    admin_user = os.getenv("ADMIN_USERNAME", "admin")
    session["admin_dashboard_previous_visit"] = previous_admin_dashboard_visit(app.config, admin_user)
    record_admin_dashboard_visit(app.config, admin_user)
    cached = read_dashboard_cache(app.config, request.args, allow_stale=True)
    if not cached:
        enqueue_dashboard_refresh(app.config, request.args)
        return render_template("admin/dashboard_loading.html", title="Analytics", dashboard_args=dict(request.args))
    if not cached["fresh"]:
        enqueue_dashboard_refresh(app.config, request.args)
    dashboard = cached["dashboard"]
    dashboard["cache_created_at"] = cached["created_at"]
    return render_template("admin/dashboard.html", title="Analytics", dashboard=dashboard, admin_user=admin_user, analytics_page=True)


@app.route("/admin/dashboard/status")
@login_required
def admin_dashboard_status():
    cached = read_dashboard_cache(app.config, request.args, allow_stale=True)
    if not cached or not cached["fresh"]:
        enqueue_dashboard_refresh(app.config, request.args)
    return jsonify({"ready": bool(cached and cached["fresh"]), "updated_at": cached["created_at"] if cached else ""})


@app.route("/admin/dashboard/since-last-visit")
@login_required
def admin_dashboard_since_last_visit():
    previous_visit = session.get("admin_dashboard_previous_visit", "")
    store = analytics.analytics_store(app.config)
    started = time.perf_counter()
    payload = dashboard_since_last_visit(app.config, store, previous_visit)
    app.logger.info("admin_dashboard_timing operation=since_last_visit elapsed_ms=%d", (time.perf_counter() - started) * 1000)
    return jsonify(payload)


@app.route("/admin/analytics/events")
@login_required
def admin_analytics_events():
    start, end, range_name = analytics.date_range_from_args(request.args)
    filters = analytics.filters_from_args(request.args)
    result = analytics.analytics_store(app.config).query_events(start, end, filters, page=request.args.get("page", 1), page_size=50)
    return render_template(
        "admin/analytics_events.html",
        title="Event Explorer",
        result=result,
        filters=filters,
        range_name=range_name,
        start=start.date().isoformat(),
        end=(end - timedelta(days=1)).date().isoformat(),
        storage=analytics.storage_health(app.config),
    )


@app.route("/admin/analytics/export.csv")
@login_required
def admin_analytics_export():
    start, end, _range_name = analytics.date_range_from_args(request.args)
    filters = analytics.filters_from_args(request.args)
    body = analytics.analytics_store(app.config).export_events(start, end, filters)
    filename = f"jsm-analytics-events-{start.date()}-to-{(end - timedelta(days=1)).date()}.csv"
    return body, {"Content-Type": "text/csv; charset=utf-8", "Content-Disposition": f"attachment; filename={filename}"}


@app.route("/admin/analytics/export/<kind>.csv")
@login_required
def admin_analytics_named_export(kind):
    dashboard = build_admin_dashboard(app.config, request.args)
    body = dashboard_csv_export(kind, dashboard)
    filename = f"jsm-{re.sub(r'[^a-z0-9-]', '-', kind.lower())}-{dashboard['start']}-to-{dashboard['end']}.csv"
    return body, {"Content-Type": "text/csv; charset=utf-8", "Content-Disposition": f"attachment; filename={filename}"}


@app.route("/admin/analytics/report")
@login_required
def admin_analytics_report():
    dashboard = build_admin_dashboard(app.config, request.args)
    return render_template("admin/analytics_report.html", title="Printable Report", dashboard=dashboard, admin_user=os.getenv("ADMIN_USERNAME", "admin"))


@app.route("/admin/analytics/board")
@login_required
def admin_analytics_board_report():
    dashboard = build_admin_dashboard(app.config, request.args)
    return render_template("admin/analytics_board.html", title="Board Summary", dashboard=dashboard, admin_user=os.getenv("ADMIN_USERNAME", "admin"))


@app.route("/admin/analytics/page")
@login_required
def admin_analytics_page_report():
    page_path = request.args.get("page_path", "/")
    start, end, range_name = analytics.date_range_from_args(request.args)
    filters = {"page_path": page_path, "environment": analytics.analytics_environment(app.config)}
    summary = analytics.analytics_store(app.config).query_summary(start, end, filters)
    events = analytics.analytics_store(app.config).query_events(start, end, filters, page=1, page_size=25)
    recommendations = []
    totals = summary["totals"]
    page_metrics = [
        {"label": "Engagement Rate", "value": analytics.percent_label(analytics.numeric_rate(totals.get("engaged_sessions", 0), totals.get("anonymous_sessions", 0))), "note": "Sessions with 30s engaged or 75% scroll."},
        {"label": "30s Engaged", "value": totals.get("engaged_30s", 0), "note": "Fires once per page view after active time."},
        {"label": "75% Read", "value": totals.get("scroll_75", 0), "note": "Scroll-depth event, once per page view."},
        {"label": "Book Click Rate", "value": analytics.percent_label(analytics.numeric_rate(totals.get("book_action_sessions", 0), totals.get("anonymous_sessions", 0))), "note": "Book-action sessions divided by page sessions."},
        {"label": "Newsletter Signup Rate", "value": analytics.percent_label(analytics.numeric_rate(totals.get("newsletter_signup_sessions", 0), totals.get("anonymous_sessions", 0))), "note": "Signup sessions divided by page sessions."},
    ]
    if page_path == "/book":
        page_metrics.extend([
            {"label": "Preview Rate", "value": analytics.percent_label(analytics.numeric_rate(totals.get("book_preview_clicks", 0), totals.get("anonymous_sessions", 0))), "note": "Preview clicks divided by page sessions."},
            {"label": "Retailer Click Rate", "value": analytics.percent_label(analytics.numeric_rate(totals.get("retailer_clicks", 0), totals.get("anonymous_sessions", 0))), "note": "Retailer clicks divided by page sessions."},
            {"label": "Signed-Copy Transition Rate", "value": analytics.percent_label(analytics.numeric_rate(totals.get("signed_cta_clicks", 0), totals.get("anonymous_sessions", 0))), "note": "Signed-copy CTA clicks divided by page sessions."},
        ])
    if page_path == "/book/signed":
        page_metrics.append({"label": "Checkout Start Rate", "value": analytics.percent_label(analytics.numeric_rate(totals.get("direct_checkout_sessions", 0), totals.get("anonymous_sessions", 0))), "note": "Checkout-start sessions divided by signed page sessions."})
    if totals.get("page_views", 0) >= 10 and not totals.get("book_actions", 0):
        recommendations.append("This page has traffic but no recorded book action. Test a contextual book or signed-copy CTA.")
    if totals.get("anonymous_sessions", 0) >= 20 and totals.get("engaged_sessions", 0) and not totals.get("meaningful_action_sessions", 0):
        recommendations.append("This page is getting engaged sessions but no meaningful actions. Test a clearer contextual next step.")
    if totals.get("anonymous_sessions", 0) < 20:
        recommendations.append("Not enough traffic yet for reliable page-level comparisons.")
    if totals.get("newsletter_signup_attempts", 0) and totals.get("newsletter_signups", 0) == 0:
        recommendations.append("Signup attempts are not becoming successful signup events. Check the Mailchimp flow for this page.")
    if not recommendations:
        recommendations.append("No page-specific opportunity stands out yet. More activity will improve this readout.")
    return render_template(
        "admin/analytics_page.html",
        title="Page Analytics",
        page_path=page_path,
        summary=summary,
        events=events,
        page_metrics=page_metrics,
        traffic_sources=summary.get("traffic_sources", []),
        recommendations=recommendations,
        range_name=range_name,
        start=start.date().isoformat(),
        end=(end - timedelta(days=1)).date().isoformat(),
    )


@app.route("/analytics/events", methods=["POST"])
def collect_analytics_events():
    if not analytics.analytics_enabled(app.config):
        return jsonify({"ok": True, "stored": 0, "disabled": True}), 202
    if not analytics.same_origin_request(request, app.config["SITE_DOMAIN"]):
        return jsonify({"ok": False, "message": "Analytics request was not accepted."}), 403
    try:
        events = analytics.parse_event_request(request, app.config)
        for event in events:
            analytics.enrich_event_with_request(event, request)
        result = analytics.analytics_store(app.config).store_events(events)
    except analytics.AnalyticsValidationError as error:
        return jsonify({"ok": False, "message": str(error)}), 400
    except Exception:
        return jsonify({"ok": False, "message": "Analytics event could not be recorded."}), 202
    return jsonify({"ok": True, "stored": result["inserted"], "duplicates": result["duplicates"]}), 202


@app.route("/admin/content")
@login_required
def admin_content_index():
    posts = get_posts()
    query = request.args.get("q", "").strip().lower()
    series = request.args.get("series", "").strip()
    tag = request.args.get("tag", "").strip().lower()
    author = request.args.get("author", "").strip().lower()
    if query:
        posts = [post for post in posts if query in post["title"].lower() or query in post["slug"].lower() or query in post["excerpt"].lower()]
    if series:
        posts = [post for post in posts if post.get("series") == series]
    if tag:
        posts = [post for post in posts if tag in [item.lower() for item in post.get("tags", [])]]
    if author:
        posts = [post for post in posts if author in post.get("author", "").lower()]
    for post in posts:
        try:
            post["updated"] = datetime.fromtimestamp(post["path"].stat().st_mtime).date().isoformat()
        except OSError:
            post["updated"] = ""
    try:
        start, end, _range_name = analytics.date_range_from_args(request.args)
        content_summary = analytics.analytics_store(app.config).query_summary(
            start,
            end,
            {"environment": analytics.analytics_environment(app.config)},
        )
    except Exception:
        content_summary = analytics.build_empty_summary()
    metrics_by_page = {row["page"]: row for row in content_summary.get("top_content", [])}
    for post in posts:
        health = editorial_health_for_post(post, metrics_by_page.get(f"/blogs/{post['slug']}", {}))
        post["health"] = health
    all_posts = get_posts()
    return render_template(
        "admin/content.html",
        title="Content Studio",
        posts=posts,
        series_options=sorted({post.get("series") for post in all_posts if post.get("series")}),
        tag_options=sorted({tag for post in all_posts for tag in post.get("tags", [])})[:80],
        filters={"q": request.args.get("q", ""), "series": series, "tag": request.args.get("tag", ""), "author": request.args.get("author", "")},
    )


@app.route("/admin/content/<slug>/revisions")
@login_required
def admin_content_revisions(slug):
    post = get_post(slug)
    if not post:
        abort(404)
    return render_template("admin/revisions.html", title="Revisions", post=post, revisions=blog_revisions(slug))


@app.route("/admin/content/<slug>/seo-health")
@login_required
def admin_content_seo_health(slug):
    post = get_post(slug)
    if not post:
        abort(404)
    start, end, range_name = analytics.date_range_from_args(request.args)
    filters = {"page_path": f"/blogs/{slug}", "environment": analytics.analytics_environment(app.config)}
    try:
        summary = analytics.analytics_store(app.config).query_summary(start, end, filters)
        page_metrics = (summary.get("top_content") or [{}])[0]
    except Exception:
        summary = analytics.build_empty_summary()
        page_metrics = {}
    health = editorial_health_for_post(post, page_metrics)
    return render_template(
        "admin/content_health.html",
        title="SEO Health",
        post=post,
        health=health,
        summary=summary,
        range_name=range_name,
        start=start.date().isoformat(),
        end=(end - timedelta(days=1)).date().isoformat(),
    )


@app.route("/admin/annotations", methods=["POST"])
@login_required
def admin_annotation_create():
    validate_admin_csrf()
    admin_user = os.getenv("ADMIN_USERNAME", "admin")
    try:
        create_annotation(app.config, request.form, admin_user)
        flash("Annotation added.", "success")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(request.referrer or url_for("admin_analytics"))


@app.route("/admin/annotations/<int:annotation_id>/edit", methods=["POST"])
@login_required
def admin_annotation_edit(annotation_id):
    validate_admin_csrf()
    try:
        update_annotation(app.config, annotation_id, request.form)
        flash("Annotation updated.", "success")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(request.referrer or url_for("admin_analytics"))


@app.route("/admin/annotations/<int:annotation_id>/delete", methods=["POST"])
@login_required
def admin_annotation_delete(annotation_id):
    validate_admin_csrf()
    delete_annotation(app.config, annotation_id)
    flash("Annotation deleted.", "info")
    return redirect(request.referrer or url_for("admin_analytics"))


@app.route("/admin/site-audit/run", methods=["POST"])
@login_required
def admin_site_audit_run():
    validate_admin_csrf()
    admin_user = os.getenv("ADMIN_USERNAME", "admin")
    run_site_audit(app.config, admin_user)
    flash("Site audit completed.", "success")
    return redirect(url_for("admin_analytics") + "#sitehealth")


@app.route("/admin/campaign-note", methods=["POST"])
@login_required
def admin_campaign_note():
    validate_admin_csrf()
    flash("Campaign notes were replaced by first-party campaign attribution and the campaign link builder.", "info")
    return redirect(url_for("admin_analytics"))


@app.errorhandler(404)
def not_found(error):
    if not request.path.startswith("/admin") and not request.path.startswith("/api"):
        try:
            analytics.analytics_store(app.config).store_event(
                {
                    "event_id": f"404:{uuid.uuid4().hex}",
                    "schema_version": 1,
                    "event_name": "page_not_found",
                    "event_category": "diagnostic",
                    "occurred_at": analytics.utc_now_iso(),
                    "client_occurred_at": "",
                    "page_path": analytics.normalize_path(request.path),
                    "page_title": "Page Not Found",
                    "landing_page": analytics.normalize_path(request.path),
                    "content_id": "",
                    "content_type": "",
                    "article_slug": "",
                    "series": "",
                    "element_id": "",
                    "element_label": "404",
                    "element_type": "server",
                    "element_position": "error_handler",
                    "destination_url": "",
                    "destination_domain": "",
                    "referrer_url": request.referrer or "",
                    "referrer_domain": analytics.domain_for(request.referrer),
                    "source": "",
                    "medium": "",
                    "campaign": "",
                    "term": "",
                    "campaign_content": "",
                    "gclid": "",
                    "gbraid": "",
                    "wbraid": "",
                    "anonymous_session_id": "",
                    "device_category": "",
                    "environment": analytics.analytics_environment(app.config),
                    "metadata": {"status": "404"},
                }
            )
        except Exception:
            pass
    return render_template("404.html", title="Page Not Found"), 404


if __name__ == "__main__":
    app.run(debug=True)
