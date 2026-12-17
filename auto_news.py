

import os
import re
import json
import glob
import time
import html
import hashlib
import subprocess

import requests
import feedparser
from gtts import gTTS
from PIL import Image, ImageDraw, ImageFont


# ========== SETTINGS ==========

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
FB_PAGE_ID = os.getenv("FB_PAGE_ID")
FB_PAGE_TOKEN = os.getenv("FB_PAGE_TOKEN")

GEMINI_MODEL = "gemini-3.5-flash-lite"
GRAPH_API = "https://graph.facebook.com/v27.0"

PAGE_NAME = "আপনার নিউজ পেজের নাম"

MAX_POSTS = 1
OUTPUT_DIR = "output"
SEEN_FILE = "seen.txt"

FEEDS = {
    "প্রথম আলো": "https://www.prothomalo.com/feed",
    "ডেইলি স্টার": "https://www.thedailystar.net/frontpage/rss.xml",
    "বাংলা ট্রিবিউন": "https://www.banglatribune.com/feed",
    "যুগান্তর": "https://www.jugantor.com/feed/rss.xml"
}


# ========== CHECK SETTINGS ==========

for key, value in {
    "GEMINI_API_KEY": GEMINI_API_KEY,
    "FB_PAGE_ID": FB_PAGE_ID,
    "FB_PAGE_TOKEN": FB_PAGE_TOKEN
}.items():
    if not value:
        raise RuntimeError(f"GitHub Secret missing: {key}")


os.makedirs(OUTPUT_DIR, exist_ok=True)


# ========== BANGLA FONT ==========

def find_font():
    paths = glob.glob(
        "/usr/share/fonts/**/*Bengali*.ttf",
        recursive=True
    )
    bold = [p for p in paths if "Bold" in p]

    if bold:
        return bold[0]
    if paths:
        return paths[0]

    raise RuntimeError("বাংলা ফন্ট পাওয়া যায়নি")


FONT_PATH = find_font()


# ========== DUPLICATE CHECK ==========

def load_seen():
    if not os.path.exists(SEEN_FILE):
        return set()

    with open(SEEN_FILE, encoding="utf-8") as f:
        return set(line.strip() for line in f if line.strip())


def save_seen(link):
    with open(SEEN_FILE, "a", encoding="utf-8") as f:
        f.write(link + "\n")


# ========== CLEAN RSS TEXT ==========

def clean_text(value):
    value = html.unescape(value or "")
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


# ========== COLLECT NEWS ==========

def collect_news(seen):
    items = []

    for source, url in FEEDS.items():
        try:
            response = requests.get(
                url,
                timeout=30,
                headers={"User-Agent": "AutoNewsBot/1.0"}
            )
            response.raise_for_status()
            feed = feedparser.parse(response.content)

        except Exception as e:
            print("RSS error:", source, e)
            continue

        for entry in feed.entries:
            link = entry.get("link", "").strip()
            title = clean_text(entry.get("title", ""))

            if not link or not title or link in seen:
                continue

            description = clean_text(entry.get("summary", ""))

            if not description and entry.get("content"):
                description = clean_text(
                    entry["content"][0].get("value", "")
                )

            # Avoid making up details from a headline alone
            if len(description) < 80:
                print("পর্যাপ্ত তথ্য নেই, বাদ:", title)
                continue

            items.append({
                "source": source,
                "title": title,
                "description": description[:2500],
                "link": link
            })

    return items


# ========== GEMINI AI SUMMARY ==========

def summarize(item):

    prompt = f"""
তুমি একজন দায়িত্বশীল বাংলাদেশি বাংলা সংবাদ সম্পাদকের ভূমিকা পালন করবে।

নিচের RSS তথ্য ব্যবহার করে নতুন ভাষায় সংবাদ তৈরি করো।

নিয়ম:
১. মূল সংবাদ হুবহু কপি করবে না।
২. দেওয়া তথ্যের বাইরে কোনো ঘটনা বা সংখ্যা বানাবে না।
৩. তথ্য অসম্পূর্ণ হলে স্পষ্টভাবে সীমাবদ্ধতা উল্লেখ করবে।
৪. কোনো রাজনৈতিক বা সংবেদনশীল খবর হলে নিরপেক্ষ থাকবে।
৫. আকর্ষণীয় কিন্তু বিভ্রান্তিকর শিরোনাম লিখবে না।
৬. ২-৩ বাক্যের ছোট সারাংশ লিখবে।
৭. ২০-২৫ সেকেন্ডের বাংলা ভয়েস স্ক্রিপ্ট লিখবে।

শুধু JSON দাও:

{{
  "headline": "ছোট বাংলা শিরোনাম",
  "summary": "নিজের ভাষায় ২-৩ বাক্যের সারাংশ",
  "reel_script": "বাংলা ভয়েস স্ক্রিপ্ট",
  "hashtags": ["#বাংলাদেশ", "#সংবাদ", "#খবর"]
}}

সূত্র: {item['source']}
মূল শিরোনাম: {item['title']}
RSS বিবরণ: {item['description']}
"""

    url = (
        "https://generativelanguage.googleapis.com/v1beta/"
        f"models/{GEMINI_MODEL}:generateContent"
    )

    response = requests.post(
        url,
        params={"key": GEMINI_API_KEY},
        json={
            "contents": [{
                "parts": [{"text": prompt}]
            }],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.3
            }
        },
        timeout=90
    )

    response.raise_for_status()

    result = response.json()
    answer = result["candidates"][0]["content"]["parts"][0]["text"]

    data = json.loads(answer)

    for key in ("headline", "summary", "reel_script", "hashtags"):
        if key not in data:
            raise ValueError("Gemini response incomplete")

    if not isinstance(data["hashtags"], list):
        raise ValueError("Hashtags must be a list")

    return data


# ========== BANGLA TEXT WRAPPING ==========

def wrap_bangla(text, max_chars=23):
    words = text.split()
    lines = []
    line = ""

    for word in words:
        test = (line + " " + word).strip()

        if len(test) > max_chars and line:
            lines.append(line)
            line = word
        else:
            line = test

    if line:
        lines.append(line)

    return lines


# ========== MAKE 9:16 THUMBNAIL ==========

def make_thumbnail(data, source, name):

    W, H = 1080, 1920

    img = Image.new("RGB", (W, H), (12, 20, 40))
    draw = ImageDraw.Draw(img)

    # Background decoration
    draw.rectangle([0, 0, W, 35], fill=(220, 38, 38))
    draw.ellipse([730, 100, 1250, 620], fill=(25, 45, 75))
    draw.rounded_rectangle(
        [55, 100, 1025, 1800],
        radius=45,
        fill=(20, 35, 60),
        outline=(65, 90, 125),
        width=4
    )

    headline_font = ImageFont.truetype(FONT_PATH, 82)
    summary_font = ImageFont.truetype(FONT_PATH, 43)
    small_font = ImageFont.truetype(FONT_PATH, 35)

    draw.text(
        (100, 240),
        "আজকের গুরুত্বপূর্ণ খবর",
        font=small_font,
        fill=(255, 195, 50)
    )

    y = 420

    for line in wrap_bangla(data["headline"], 19):
        draw.text(
            (100, y),
            line,
            font=headline_font,
            fill="white",
            stroke_width=1
        )
        y += 125

    draw.line(
        [100, y + 40, 970, y + 40],
        fill=(220, 38, 38),
        width=7
    )

    y += 115

    for line in wrap_bangla(data["summary"], 35):
        draw.text(
            (100, y),
            line,
            font=summary_font,
            fill=(220, 230, 245)
        )
        y += 75

    draw.rounded_rectangle(
        [100, 1510, 980, 1640],
        radius=25,
        fill=(150, 30, 35)
    )

    draw.text(
        (130, 1550),
        "সূত্র: " + source,
        font=small_font,
        fill="white"
    )

    draw.text(
        (100, 1690),
        PAGE_NAME,
        font=small_font,
        fill=(255, 200, 65)
    )

    path = os.path.join(OUTPUT_DIR, name + ".jpg")
    img.save(path, quality=95)

    return path


# ========== AI VOICE + ANIMATED REEL ==========

def make_reel(image_path, script, name):

    audio_path = os.path.join(OUTPUT_DIR, name + ".mp3")
    video_path = os.path.join(OUTPUT_DIR, name + ".mp4")

    # Bengali synthetic voice
    tts = gTTS(
        text=script,
        lang="bn",
        slow=False
    )
    tts.save(audio_path)

    # Animated zoom video
    cmd = [
        "ffmpeg",
        "-y",
        "-loop", "1",
        "-framerate", "30",
        "-i", image_path,
        "-i", audio_path,
        "-filter_complex",
        "[0:v]zoompan="
        "z='min(zoom+0.0005,1.08)':"
        "x='iw/2-(iw/zoom/2)':"
        "y='ih/2-(ih/zoom/2)':"
        "d=1:s=1080x1920:fps=30,"
        "format=yuv420p[v]",
        "-map", "[v]",
        "-map", "1:a",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-c:a", "aac",
        "-b:a", "128k",
        "-shortest",
        "-movflags", "+faststart",
        video_path
    ]

    subprocess.run(cmd, check=True)

    return video_path


# ========== FACEBOOK REELS UPLOAD ==========

def post_reel(video_path, caption):

    endpoint = f"{GRAPH_API}/{FB_PAGE_ID}/video_reels"

    # Step 1: Start upload
    start_response = requests.post(
        endpoint,
        data={
            "upload_phase": "start",
            "access_token": FB_PAGE_TOKEN
        },
        timeout=60
    )

    start_response.raise_for_status()
    start = start_response.json()

    video_id = start.get("video_id")
    upload_url = start.get("upload_url")

    if not video_id or not upload_url:
        raise RuntimeError(f"Facebook start failed: {start}")

    # Step 2: Upload video
    file_size = os.path.getsize(video_path)

    with open(video_path, "rb") as video_file:
        upload = requests.post(
            upload_url,
            headers={
                "Authorization": "OAuth " + FB_PAGE_TOKEN,
                "offset": "0",
                "file_size": str(file_size)
            },
            data=video_file,
            timeout=600
        )

    upload.raise_for_status()

    # Step 3: Publish Reel
    finish = requests.post(
        endpoint,
        data={
            "upload_phase": "finish",
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "description": caption,
            "is_ai_generated": "true",
            "access_token": FB_PAGE_TOKEN
        },
        timeout=120
    )

    finish.raise_for_status()
    result = finish.json()

    if result.get("success") is not True:
        raise RuntimeError(f"Facebook publish failed: {result}")

    print("Facebook Reel published:", video_id)

    return True


# ========== MAIN SYSTEM ==========

def run_once():

    print("নতুন খবর খোঁজা হচ্ছে...")

    seen = load_seen()
    items = collect_news(seen)

    if not items:
        print("নতুন উপযুক্ত খবর পাওয়া যায়নি।")
        return

    item = items[0]

    try:
        print("সংবাদ তৈরি হচ্ছে:", item["title"])

        data = summarize(item)

        name = hashlib.sha256(
            item["link"].encode("utf-8")
        ).hexdigest()[:12]

        image = make_thumbnail(
            data,
            item["source"],
            name
        )

        video = make_reel(
            image,
            data["reel_script"],
            name
        )

        caption = (
            data["headline"] + "\n\n"
            + data["summary"] + "\n\n"
            + "সূত্র: " + item["source"] + "\n"
            + item["link"] + "\n\n"
            + " ".join(data["hashtags"])
            + "\n\n"
            + "AI দিয়ে তৈরি সংবাদ সংক্ষিপ্তসার।"
        )

        # Publish first; mark seen only after success
        post_reel(video, caption)

        save_seen(item["link"])

        print("কাজ সম্পূর্ণ হয়েছে!")

    except Exception as e:
        print("সংবাদ প্রকাশে সমস্যা:", str(e))
        raise


if __name__ == "__main__":
    run_once()
