from flask import Flask, request, jsonify, session
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime
import os, requests
from dotenv import load_dotenv

# Load env
load_dotenv()

app = Flask(__name__)

# CORS for front-end
CORS(app, supports_credentials=True, resources={
    r"/api/*": {
        "origins": [
            "http://127.0.0.1:8000",
            "http://localhost:8000"
        ]
    }
})

# SESSION FIX (FINAL)
app.secret_key = os.getenv("SECRET_KEY", "supersecretkey")
app.config.update(
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=False,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_DOMAIN=None
)

# Database
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{os.path.join(BASE_DIR, 'air_quality.db')}"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
db = SQLAlchemy(app)

# MODELS
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)

class City(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    country = db.Column(db.String(100))
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)

class AQIData(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    city_id = db.Column(db.Integer, db.ForeignKey("city.id"))
    aqi = db.Column(db.Integer)
    category = db.Column(db.String(80))
    pm25 = db.Column(db.Float)
    pm10 = db.Column(db.Float)
    o3 = db.Column(db.Float)
    no2 = db.Column(db.Float)
    so2 = db.Column(db.Float)
    co = db.Column(db.Float)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)

class SearchHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    city_id = db.Column(db.Integer, db.ForeignKey("city.id"))
    search_timestamp = db.Column(db.DateTime, default=datetime.utcnow)

# HELPERS
def get_aqi_category(aqi):
    if aqi <= 50: return "Good"
    if aqi <= 100: return "Moderate"
    if aqi <= 150: return "Unhealthy for Sensitive Groups"
    if aqi <= 200: return "Unhealthy"
    if aqi <= 300: return "Very Unhealthy"
    return "Hazardous"

def get_health_advice(cat):
    return {
        "Good": "Air quality is satisfactory.",
        "Moderate": "Sensitive individuals should limit outdoor exertion.",
        "Unhealthy for Sensitive Groups": "Reduce prolonged outdoor exertion.",
        "Unhealthy": "General public may feel health effects.",
        "Very Unhealthy": "Avoid outdoor activities.",
        "Hazardous": "Emergency conditions. Stay indoors."
    }.get(cat, "")

def fetch_aqi(city):
    key = os.getenv("OPENWEATHER_API_KEY")
    if not key:
        return None

    # GET coordinates
    geo = requests.get(
        f"http://api.openweathermap.org/geo/1.0/direct?q={city}&limit=1&appid={key}"
    ).json()

    if not geo:
        return None

    lat, lon = geo[0]["lat"], geo[0]["lon"]
    cname = geo[0]["name"]
    country = geo[0].get("country", "")

    # GET raw pollution data
    aqi_res = requests.get(
        f"http://api.openweathermap.org/data/2.5/air_pollution?lat={lat}&lon={lon}&appid={key}"
    ).json()

    if "list" not in aqi_res:
        return None

    rec = aqi_res["list"][0]
    comp = rec["components"]

    pm25 = comp.get("pm2_5", 0)
    pm10 = comp.get("pm10", 0)

    # ---- ACCURATE PM2.5 → AQI CONVERSION ----
    def pm25_to_aqi(pm25):
        breakpoints = [
            (0.0, 12.0, 0, 50),
            (12.1, 35.4, 51, 100),
            (35.5, 55.4, 101, 150),
            (55.5, 150.4, 151, 200),
            (150.5, 250.4, 201, 300),
            (250.5, 350.4, 301, 400),
            (350.5, 500.4, 401, 500)
        ]
        for low, high, aqi_low, aqi_high in breakpoints:
            if low <= pm25 <= high:
                return round(((aqi_high - aqi_low) / (high - low)) * (pm25 - low) + aqi_low)
        return 500

    # Accurate AQI
    aqi = pm25_to_aqi(pm25)
    category = get_aqi_category(aqi)

    return {
        "city": cname,
        "lat": lat,
        "lon": lon,
        "country": country,
        "aqi": aqi,
        "category": category,
        "pm25": pm25,
        "pm10": pm10,
        "o3": comp.get("o3"),
        "no2": comp.get("no2"),
        "so2": comp.get("so2"),
        "co": comp.get("co")
    }

# ROUTES
@app.route("/api/register", methods=["POST"])
def register():
    data = request.json
    if User.query.filter_by(email=data["email"]).first():
        return jsonify({"error": "Email already exists"}), 409

    user = User(
        name=data["name"],
        email=data["email"],
        password=generate_password_hash(data["password"])
    )
    db.session.add(user)
    db.session.commit()
    return jsonify({"message": "Registered"}), 201

@app.route("/api/login", methods=["POST"])
def login():
    data = request.json
    u = User.query.filter_by(email=data["email"]).first()
    if not u or not check_password_hash(u.password, data["password"]):
        return jsonify({"error": "Invalid"}), 401

    session["user_id"] = u.id
    return jsonify({"message": "Success"})

@app.route("/api/logout", methods=["POST"])
def logout():
    session.pop("user_id", None)
    return jsonify({"message": "Logged out"})

@app.route("/api/aqi/search", methods=["POST"])
def aqi_search():
    if "user_id" not in session:
        return jsonify({"error": "Unauthorized"}), 401

    city_name = request.json.get("city")
    data = fetch_aqi(city_name)

    if not data:
        return jsonify({"error": "City not found"}), 404

    # store or update city
    city = City.query.filter_by(name=data["city"]).first()
    if not city:
        city = City(
            name=data["city"],
            country=data["country"],
            latitude=data["lat"],
            longitude=data["lon"]
        )
        db.session.add(city)
        db.session.commit()

    # store AQI entry
    aqi_entry = AQIData(
        city_id=city.id,
        aqi=data["aqi"],
        category=data["category"],
        pm25=data["pm25"],
        pm10=data["pm10"],
        o3=data["o3"],
        no2=data["no2"],
        so2=data["so2"],
        co=data["co"]
    )
    db.session.add(aqi_entry)
    db.session.commit()

    # store user's history
    hist = SearchHistory(
        user_id=session["user_id"],
        city_id=city.id
    )
    db.session.add(hist)
    db.session.commit()

    return jsonify({
        "city": data["city"],
        "coordinates": {"lat": data["lat"], "lon": data["lon"]},
        "aqi": data["aqi"],
        "category": data["category"],
        "pollutants": {
            "pm25": data["pm25"],
            "pm10": data["pm10"],
            "o3": data["o3"],
            "no2": data["no2"],
            "so2": data["so2"],
            "co": data["co"],
        },
        "health_advice": get_health_advice(data["category"])
    })

@app.route("/api/history", methods=["GET"])
def history():
    if "user_id" not in session:
        return jsonify({"error": "Unauthorized"}), 401

    logs = SearchHistory.query.filter_by(
        user_id=session["user_id"]
    ).order_by(SearchHistory.search_timestamp.desc()).all()

    if not logs:
        return jsonify({"message": "No search history found."})

    out = []
    for h in logs:
        city = City.query.get(h.city_id)
        aqi_latest = AQIData.query.filter_by(
            city_id=city.id
        ).order_by(AQIData.timestamp.desc()).first()

        out.append({
            "city": city.name,
            "aqi": aqi_latest.aqi if aqi_latest else None,
            "timestamp": h.search_timestamp.isoformat()
        })

    return jsonify(out)

# Run
if __name__ == "__main__":
    with app.app_context():
        db.create_all()
    app.run(host="127.0.0.1", port=5000, debug=True)