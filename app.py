import logging
import sys
import re
import time
from datetime import datetime
from functools import lru_cache
from flask import Flask, request, jsonify
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup

# ------------------ Logging Setup ------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)

# ------------------ Flask App ------------------
app = Flask(__name__)

# ------------------ Static Key Store ------------------
STATIC_KEYS = {
    "@owner": {"expiry": "2026-08-17"},   # Updated expiry
    "DEMO2DAY": {"expiry": "2026-04-25"},
    "OWNER@Z4X_Silent_Boy": {"expiry": "none"}
}

# Fixed values for response enrichment
DEVELOPER_NAME = "KEY BUY FROM OWNER @API_HUB_TRUECALLER"
WARNING_MSG = (
    "⚠️ This API is for educational purposes only. "
    "Use it to search details of frauds/scammers and for awareness. "
    "Do not use for illegal activities. "
    "The owner is not responsible for misuse. ⚠️"
)

# Vehicle info cache
VEHICLE_CACHE = {}
CACHE_TTL = 10 * 60 * 1000  # 10 minutes in milliseconds

# ------------------ Session with Retry ------------------
def get_session():
    session = requests.Session()
    retry = Retry(
        total=2,
        backoff_factor=0.5,
        status_forcelist=[500, 502, 503, 504]
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=20, pool_maxsize=20)
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    session.timeout = 10
    return session

session = get_session()

# ------------------ Key Validation Helpers ------------------
def validate_api_key(key):
    """Return (is_valid, expiry_str, error_message)"""
    if not key:
        return False, None, "Missing API Key"
    key_data = STATIC_KEYS.get(key)
    if not key_data:
        return False, None, "Invalid API Key"
    expiry_str = key_data.get("expiry")
    if not expiry_str:
        return False, None, "Invalid Key Configuration"
    try:
        expiry_date = datetime.strptime(expiry_str, "%Y-%m-%d")
        if expiry_date < datetime.now():
            return False, None, "API Key Expired"
    except ValueError:
        return False, None, "Invalid Expiry Format"
    return True, expiry_str, None

def get_key_expiry(key):
    """Return expiry string for a valid key, or None"""
    data = STATIC_KEYS.get(key)
    return data.get("expiry") if data else None

# ------------------ Enrich Response ------------------
def enrich_response(data, key):
    """Add mandatory fields to the response dictionary"""
    expiry = get_key_expiry(key)
    data["API KEY validity"] = f"Valid until {expiry} IST" if expiry else "Unknown"
    data["DEVLOPER"] = DEVELOPER_NAME
    data["warning"] = WARNING_MSG
    return data

# ------------------ Error Response Helper ------------------
def error_response(message, status=400):
    return jsonify({"success": False, "message": message}), status

# ------------------ Generic Fetch with Timeout ------------------
def fetch_json(url, params=None, method='GET', json_data=None):
    """Fetch JSON from a URL with timeout and error handling"""
    try:
        if method.upper() == 'GET':
            resp = session.get(url, params=params, timeout=10)
        elif method.upper() == 'POST':
            resp = session.post(url, params=params, json=json_data, timeout=10)
        else:
            raise ValueError("Unsupported method")
        resp.raise_for_status()
        return resp.json()
    except requests.exceptions.Timeout:
        logger.error(f"Timeout fetching {url}")
        return None
    except requests.exceptions.RequestException as e:
        logger.error(f"Request error for {url}: {e}")
        return None
    except ValueError as e:
        logger.error(f"JSON decode error for {url}: {e}")
        return None

# ------------------ Number Info with Fallback ------------------
def fetch_number_info(number):
    """Primary + fallback for number info, returns normalized dict or None"""
    primary_url = "https://num-to-info.asurpapa.workers.dev/api"
    fallback_url = "https://anon-num-info.vercel.app/num"

    # Primary attempt
    params = {"key": "Demo", "number": number}
    data = fetch_json(primary_url, params=params)
    if data and data.get("status") is True and data.get("result"):
        result = data["result"]
        # Normalize primary response
        return {
            "phoneNumber": result.get("phoneNumber"),
            "name": result.get("name"),
            "fathersName": result.get("fathersName"),
            "address": result.get("address"),
            "ALT": result.get("ALT"),
            "circle": result.get("circle"),
            "aadharNumber": result.get("aadharNumber"),
            "email": result.get("email")
        }

    # Fallback attempt
    logger.info(f"Primary number API failed, using fallback for {number}")
    params_fb = {"key": "tnum1906", "num": number}
    fb_data = fetch_json(fallback_url, params=params_fb)
    if fb_data and fb_data.get("response", {}).get("parameters", {}).get("success") is True:
        data_list = fb_data.get("response", {}).get("data")
        if data_list and isinstance(data_list, list) and len(data_list) > 0:
            first = data_list[0]
            # Normalize fallback fields
            return {
                "phoneNumber": first.get("num"),
                "name": first.get("name"),
                "fathersName": first.get("fname"),
                "address": first.get("address"),
                "ALT": first.get("alt"),
                "circle": first.get("circle"),
                "aadharNumber": first.get("aadhar"),
                "email": first.get("email")
            }
    return None

# ------------------ Vehicle Info Helpers ------------------
def normalize_reg(reg):
    """Remove spaces, uppercase, trim"""
    return re.sub(r'\s+', '', reg).upper().strip()

def clean_text(text):
    if not text:
        return ''
    return re.sub(r'\s+', ' ', text).replace('"', '').replace("'", '').strip()

def extract_value(soup, label):
    """Extract value for a given label from BeautifulSoup object"""
    # Find element that contains the label text
    label_elem = None
    for elem in soup.find_all():
        txt = elem.get_text(strip=True)
        if txt == label or txt == label + ':' or txt.startswith(label + ' '):
            label_elem = elem
            break
    if not label_elem:
        return None

    # Try next sibling
    sibling = label_elem.find_next_sibling()
    if sibling and sibling.get_text(strip=True):
        return clean_text(sibling.get_text())

    # Try parent's next sibling
    parent = label_elem.parent
    if parent:
        parent_sibling = parent.find_next_sibling()
        if parent_sibling and parent_sibling.get_text(strip=True):
            return clean_text(parent_sibling.get_text())
        # Try <p> inside parent
        p = parent.find('p')
        if p and p.get_text(strip=True):
            return clean_text(p.get_text())

    # Try next <p> after label_elem
    next_p = label_elem.find_next('p')
    if next_p and next_p.get_text(strip=True):
        return clean_text(next_p.get_text())

    return None

def extract_image_urls(soup, base_url='https://vahanx.in'):
    """Extract all image URLs from the page"""
    urls = set()
    # img tags
    for img in soup.find_all('img'):
        src = img.get('src')
        if src:
            if src.startswith('//'):
                src = 'https:' + src
            elif src.startswith('/'):
                src = base_url + src
            urls.add(src)
    # background-image style
    for elem in soup.find_all(style=True):
        style = elem.get('style', '')
        match = re.search(r'url\(["\']?([^"\'\)]+)["\']?\)', style)
        if match:
            url = match.group(1)
            if url.startswith('//'):
                url = 'https:' + url
            elif url.startswith('/'):
                url = base_url + url
            urls.add(url)
    return list(urls)

def fetch_vehicle_info(reg):
    """Scrape vehicle details from vahanx.in"""
    url = f"https://vahanx.in/rc-search/{reg}"
    headers = {
        'User-Agent': 'Mozilla/5.0 (Linux; Android 10; Mobile) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    }
    try:
        resp = session.get(url, timeout=15, headers=headers)
        resp.raise_for_status()
    except Exception as e:
        logger.error(f"Vehicle fetch error: {e}")
        return None, None

    soup = BeautifulSoup(resp.text, 'lxml')

    field_map = {
        'Owner Name': 'owner_name',
        "Father's Name": 'father_name',
        'Owner Serial No': 'owner_serial',
        'Model Name': 'model_name',
        'Maker Model': 'maker_model',
        'Vehicle Class': 'vehicle_class',
        'Fuel Type': 'fuel_type',
        'Fuel Norms': 'fuel_norms',
        'Registration Date': 'registration_date',
        'Insurance Company': 'insurance_company',
        'Insurance Expiry': 'insurance_expiry',
        'Fitness Upto': 'fitness_upto',
        'PUC Upto': 'puc_upto',
        'Registered RTO': 'registered_rto',
        'Address': 'address',
        'City Name': 'city',
        'Phone': 'phone',
        'Chassis Number': 'chassis_number',
        'Vehicle Age': 'vehicle_age',
        'Insurance Valid Upto': 'insurance_valid_upto',
        'Insurance Expiry In': 'insurance_expiry_in'
    }

    result = {}
    for label, key in field_map.items():
        value = extract_value(soup, label)
        if value:
            result[key] = value

    # Special extraction for Insurance Valid Upto if missing
    if not result.get('insurance_valid_upto'):
        important_div = soup.find('div', string=re.compile(r'Important Dates'))
        if important_div:
            text = important_div.get_text()
            match = re.search(r'Insurance\s*Valid\s*Upto\s*([\d\s\w,]+?(?:years|year))', text, re.I)
            if match:
                result['insurance_valid_upto'] = clean_text(match.group(1))

    # Phone extraction if missing or placeholder
    if not result.get('phone') or '20274' in result.get('phone', ''):
        phone_match = re.search(r'\(\+91\)\d{5}\s\d{5}', resp.text)
        if phone_match:
            result['phone'] = phone_match.group(0)
        else:
            alt_match = re.search(r'Phone</[^>]+>\s*<[^>]+>\s*([+()\d\s]{10,20})', resp.text, re.I)
            if alt_match:
                result['phone'] = clean_text(alt_match.group(1))

    # Fix registration date format
    if result.get('registration_date') and not re.search(r'\d{2}-(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)-\d{4}', result['registration_date']):
        date_match = re.search(r'\d{2}-(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)-\d{4}', resp.text)
        if date_match:
            result['registration_date'] = date_match.group(0)

    result['registration_number'] = reg

    # Clean insurance expiry in
    if result.get('insurance_expiry_in') and len(result['insurance_expiry_in']) > 50:
        short_match = re.search(r'(\d+\s+years?[\s,]*\d+\s+months?[\s,]*\d+\s+days?)', result['insurance_expiry_in'], re.I)
        if short_match:
            result['insurance_expiry_in'] = short_match.group(1)

    # Remove empty fields
    result = {k: v for k, v in result.items() if v}

    # Extract images
    images = extract_image_urls(soup)

    return result, images

# ------------------ Instagram Info ------------------
@lru_cache(maxsize=1024)
def fetch_instagram_profile(username, proxy=None):
    """Fetch Instagram profile data using the internal API"""
    url = f"https://i.instagram.com/api/v1/users/web_profile_info/?username={username}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "x-ig-app-id": "936619743392459",
        "Referer": f"https://www.instagram.com/{username}/",
    }
    proxies = {"http": proxy, "https": proxy} if proxy else None

    backoff = 1
    for attempt in range(4):
        try:
            resp = session.get(url, headers=headers, timeout=10, proxies=proxies)
            if resp.status_code == 200:
                return resp.json()
            elif resp.status_code in (429, 403):
                # rate limited or blocked
                time.sleep(backoff)
                backoff *= 2
            elif resp.status_code == 404:
                return {"error": "not_found", "status_code": 404}
            else:
                return {
                    "error": "http_error",
                    "status_code": resp.status_code,
                    "body": resp.text[:500],
                }
        except requests.RequestException:
            time.sleep(backoff)
            backoff *= 2
    return {"error": "request_failed"}

def parse_instagram_data(data):
    """Parse raw Instagram data into a structured dictionary"""
    if data is None:
        return None
    if "error" in data:
        return data

    try:
        user = data.get("data", {}).get("user") or data.get("user") or data.get("data")
        if not user:
            return {"error": "user_not_found", "raw": data}

        out = {
            "id": user.get("id"),
            "username": user.get("username"),
            "full_name": user.get("full_name"),
            "biography": user.get("biography"),
            "is_private": user.get("is_private"),
            "is_verified": user.get("is_verified"),
            "profile_pic_url": user.get("profile_pic_url_hd") or user.get("profile_pic_url"),
            "followers_count": (
                user.get("edge_followed_by", {}).get("count")
                or user.get("followers_count")
            ),
            "following_count": (
                user.get("edge_follow", {}).get("count")
                or user.get("following_count")
            ),
            "media_count": (
                user.get("media_count")
                or user.get("edge_owner_to_timeline_media", {}).get("count")
            ),
            "recent_media": [],
        }

        media = user.get("edge_owner_to_timeline_media") or user.get("media") or {}
        edges = media.get("edges") or media.get("items") or []
        for e in edges[:8]:
            node = e.get("node") if isinstance(e, dict) and e.get("node") else e
            if not node:
                continue
            caption = None
            if node.get("edge_media_to_caption"):
                caption_edges = node["edge_media_to_caption"].get("edges") or []
                if caption_edges and "node" in caption_edges[0]:
                    caption = caption_edges[0]["node"].get("text")
            else:
                caption = node.get("caption")

            out["recent_media"].append({
                "id": node.get("id"),
                "shortcode": node.get("shortcode"),
                "display_url": node.get("display_url") or node.get("display_src"),
                "taken_at": node.get("taken_at_timestamp") or node.get("taken_at"),
                "caption": caption,
            })
        return out
    except Exception as e:
        return {"error": "parse_error", "details": str(e), "raw": data}

# ------------------ UPI Info ------------------
# Internal constants - not exposed to users
_HALFBLOOD_URL = 'https://halfblood.famapp.in/vpa/verifyExt'
_RAZORPAY_IFSC_URL = 'https://ifsc.razorpay.com/'
_UPI_HEADERS = {
    'User-Agent': 'A015 | Android 15 | Dalvik/2.1.0 | Tetris | 318D0D6589676E17F88CCE03A86C2591C8EBAFBA |  (Build -1) | 3DB5HIEMMG',
    'Accept': 'application/json',
    'Content-Type': 'application/json',
    'authorization': 'Token eyJlbmMiOiJBMjU2Q0JDLUhTNTEyIiwiZXBrIjp7Imt0eSI6Ik9LUCIsImNydiI6Ilg0NDgiLCJ4IjoiZldEV2hlWTRyUXZRdzJQT0NCWWJpcFN6ZmJaczFPZFktWGcwZ25ORFV4VDVVNnV3TjhCLUw0Rm9PU1JQMGhKWVoyX1FiTnJqQ0s0In0sImFsZyI6IkVDREgtRVMifQ..YomDRfMtMXcQvvY5zqo1Rw.hgxy4MfXnzkqq8Xc31sYov9ggEovQJ7CebQnmeQ1RnyJBy52kHi_1kcEwX82oYZIuQaZ8FFSqIqCoIxrVJrqQflHF_ZjaU4lhwcoAV-l2_9vMjMe31FpZ9iXe56SxIGi3wEIDDyMnzWYW8N41An_srXEXj-y5nI-p1k4NEh_Ld0QwtLW4oR0NWJjySEhaeJy09H3EEZ9paJmlJPK2fKpaQ0k7eBKq6Ltib_l7kMmSJ5V7qnl5FX20mz-0IjkSa3BIOvfrkQg_TrzjzGg3l7B7g.QdQj098-_lKf08lxXEL3raDrj6gHHEYQjMAJ_7W1mPo'
}

def fetch_upi_details(upi_id):
    """Fetch UPI details using Halfblood and Razorpay APIs"""
    try:
        # Step 1: Call Halfblood API
        payload = {"upi_string": f"upi://pay?pa={upi_id}"}
        resp = session.post(_HALFBLOOD_URL, json=payload, headers=_UPI_HEADERS, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        vpa_info = data.get('data', {}).get('verify_vpa_resp')
        if not vpa_info:
            return {"error": "UPI details not found"}

        vpa_details = {
            "name": vpa_info.get("name"),
            "vpa": vpa_info.get("vpa"),
            "ifsc": vpa_info.get("ifsc")
        }
        ifsc_code = vpa_details.get("ifsc")
        result = {"vpa_details": vpa_details, "bank_details_raw": None}

        # Step 2: Fetch bank details from Razorpay IFSC (if available)
        if ifsc_code:
            try:
                bank_resp = session.get(f"{_RAZORPAY_IFSC_URL}{ifsc_code}", timeout=10)
                bank_resp.raise_for_status()
                result["bank_details_raw"] = bank_resp.json()
            except Exception:
                result["bank_details_raw"] = None  # silently ignore bank details failure
        return result
    except Exception as e:
        logger.error(f"UPI fetch error: {e}")
        return {"error": "Failed to fetch UPI details"}

# ------------------ Routes ------------------

@app.route('/num', methods=['GET'])
def num_info():
    key = request.args.get('key')
    number = request.args.get('number')
    if not key:
        return error_response("Missing API Key")
    valid, expiry, err_msg = validate_api_key(key)
    if not valid:
        return error_response(err_msg, 401 if "Expired" in err_msg else 400)
    if not number:
        return error_response("Missing 'number' parameter")

    result = fetch_number_info(number)
    if result is None:
        return error_response("Number info not found or API failure", 404)

    response = {
        "status": True,
        "result": result
    }
    response = enrich_response(response, key)
    return jsonify(response)

@app.route('/caller', methods=['GET'])
def caller_info():
    key = request.args.get('key')
    number = request.args.get('number')
    if not key:
        return error_response("Missing API Key")
    valid, expiry, err_msg = validate_api_key(key)
    if not valid:
        return error_response(err_msg, 401 if "Expired" in err_msg else 400)
    if not number:
        return error_response("Missing 'number' parameter")

    url = "https://all-api-by-z4x-six.vercel.app/caller"
    data = fetch_json(url, params={"number": number})
    if data is None or not data.get("success"):
        return error_response("Caller info not found", 404)

    response = data
    response = enrich_response(response, key)
    return jsonify(response)

@app.route('/tg', methods=['GET'])
def tg_info():
    key = request.args.get('key')
    username = request.args.get('username')
    if not key:
        return error_response("Missing API Key")
    valid, expiry, err_msg = validate_api_key(key)
    if not valid:
        return error_response(err_msg, 401 if "Expired" in err_msg else 400)
    if not username:
        return error_response("Missing 'username' parameter")

    url = "https://anon-tg-info.vercel.app/telegram"
    data = fetch_json(url, params={"key": "temp1750", "username": username})
    if data is None or not data.get("response", {}).get("parameters", {}).get("success"):
        return error_response("Telegram info not found", 404)

    response = data
    response = enrich_response(response, key)
    return jsonify(response)

@app.route('/aadhar', methods=['GET'])
def aadhar_info():
    key = request.args.get('key')
    aadhar_id = request.args.get('id')
    if not key:
        return error_response("Missing API Key")
    valid, expiry, err_msg = validate_api_key(key)
    if not valid:
        return error_response(err_msg, 401 if "Expired" in err_msg else 400)
    if not aadhar_id:
        return error_response("Missing 'id' parameter")

    url = "https://anon-num-info.vercel.app/aadhar"
    data = fetch_json(url, params={"key": "2060adr", "id": aadhar_id})
    if data is None or not data.get("response", {}).get("parameters", {}).get("success"):
        return error_response("Aadhaar info not found", 404)

    response = data
    response = enrich_response(response, key)
    return jsonify(response)

@app.route('/imei', methods=['GET'])
def imei_info():
    key = request.args.get('key')
    imei = request.args.get('imei')
    if not key:
        return error_response("Missing API Key")
    valid, expiry, err_msg = validate_api_key(key)
    if not valid:
        return error_response(err_msg, 401 if "Expired" in err_msg else 400)
    if not imei:
        return error_response("Missing 'imei' parameter")

    url = "https://imei-number-infoo.vercel.app/api/imei"
    data = fetch_json(url, params={"imei": imei})
    if data is None or data.get("status") == "Error":
        return error_response("IMEI info not found", 404)

    response = data
    response = enrich_response(response, key)
    return jsonify(response)

# ------------------ Vehicle Info Route ------------------
@app.route('/vehicle', methods=['GET'])
def vehicle_info():
    start_time = datetime.now()
    key = request.args.get('key')
    reg = request.args.get('reg')

    if not key:
        return error_response("Missing API Key")
    valid, expiry, err_msg = validate_api_key(key)
    if not valid:
        return error_response(err_msg, 401 if "Expired" in err_msg else 400)
    if not reg:
        return error_response("Missing 'reg' parameter")

    normalized = normalize_reg(reg)
    response_time = f"{(datetime.now() - start_time).total_seconds()*1000:.0f}ms"

    # Check cache
    cached = VEHICLE_CACHE.get(normalized)
    if cached and (datetime.now().timestamp()*1000 - cached['timestamp']) < CACHE_TTL:
        data = cached['data']
        images = cached.get('images', [])
        response_obj = {
            "status": "success",
            "code": 200,
            "searched_registration": normalized,
            "response_time": response_time,
            "cached": True,
            "data": data,
            "images": images
        }
        response_obj = enrich_response(response_obj, key)
        return jsonify(response_obj)

    # Fetch fresh
    data, images = fetch_vehicle_info(normalized)
    if data is None:
        # error response
        error_obj = {
            "status": "error",
            "code": 500,
            "searched_registration": normalized,
            "response_time": response_time,
            "message": "Failed to fetch vehicle details. The service may be blocked or invalid."
        }
        error_obj = enrich_response(error_obj, key)
        return jsonify(error_obj), 500

    if not data:
        error_obj = {
            "status": "error",
            "code": 404,
            "searched_registration": normalized,
            "response_time": response_time,
            "message": "Vehicle details not found. Check registration number."
        }
        error_obj = enrich_response(error_obj, key)
        return jsonify(error_obj), 404

    # Store in cache
    VEHICLE_CACHE[normalized] = {
        'timestamp': datetime.now().timestamp()*1000,
        'data': data,
        'images': images
    }

    response_obj = {
        "status": "success",
        "code": 200,
        "searched_registration": normalized,
        "response_time": response_time,
        "cached": False,
        "data": data,
        "images": images
    }
    response_obj = enrich_response(response_obj, key)
    return jsonify(response_obj)

# ------------------ Instagram Route ------------------
@app.route('/insta', methods=['GET'])
def insta_info():
    key = request.args.get('key')
    username = request.args.get('username')
    proxy = request.args.get('proxy')  # optional

    if not key:
        return error_response("Missing API Key")
    valid, expiry, err_msg = validate_api_key(key)
    if not valid:
        return error_response(err_msg, 401 if "Expired" in err_msg else 400)
    if not username:
        return error_response("Missing 'username' parameter")

    raw_data = fetch_instagram_profile(username, proxy=proxy)
    parsed = parse_instagram_data(raw_data)

    if parsed is None:
        return error_response("No response from Instagram", 502)

    if isinstance(parsed, dict) and "error" in parsed:
        status = parsed.get("status_code", 400)
        return jsonify(parsed), status

    response = parsed
    response = enrich_response(response, key)
    return jsonify(response)

# ------------------ UPI Route ------------------
@app.route('/upi', methods=['GET'])
def upi_info():
    start_time = datetime.now()
    key = request.args.get('key')
    upi_id = request.args.get('upi_id')

    if not key:
        return error_response("Missing API Key")
    valid, expiry, err_msg = validate_api_key(key)
    if not valid:
        return error_response(err_msg, 401 if "Expired" in err_msg else 400)
    if not upi_id:
        return error_response("Missing 'upi_id' parameter")

    response_time = f"{(datetime.now() - start_time).total_seconds()*1000:.0f}ms"
    result = fetch_upi_details(upi_id)

    if result.get("error"):
        error_obj = {
            "status": "error",
            "code": 400,
            "searched_upi": upi_id,
            "response_time": response_time,
            "message": result["error"]  # generic message
        }
        error_obj = enrich_response(error_obj, key)
        return jsonify(error_obj), 400

    success_obj = {
        "status": "success",
        "code": 200,
        "searched_upi": upi_id,
        "response_time": response_time,
        "source_used": "Halfblood + Razorpay",
        "data": result
    }
    success_obj = enrich_response(success_obj, key)
    return jsonify(success_obj)

# ------------------ Root / Health Check ------------------
@app.route('/', methods=['GET'])
def health():
    return jsonify({"status": "API is running", "version": "1.0"})

# ------------------ Request Logging ------------------
@app.before_request
def log_request_info():
    logger.info(
        f"Request: {request.method} {request.path} "
        f"from {request.remote_addr} "
        f"key={request.args.get('key', 'None')}"
    )

# ------------------ Main ------------------
if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)
