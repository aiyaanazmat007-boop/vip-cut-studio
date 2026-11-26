import os
import re
import sys
import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
import imageio_ffmpeg
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from youtube_transcript_api import YouTubeTranscriptApi
from groq import Groq

# API Key ab server ke Environment Variable se automatically uthegi
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()

FFMPEG_PATH = imageio_ffmpeg.get_ffmpeg_exe()

app = FastAPI()
os.makedirs("clips", exist_ok=True)
os.makedirs("downloads", exist_ok=True)
app.mount("/clips", StaticFiles(directory="clips"), name="clips")

FONT_FILE = "clips/font.ttf"
if not os.path.exists(FONT_FILE):
    for win_font in [
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\impact.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]:
        if os.path.exists(win_font):
            shutil.copyfile(win_font, FONT_FILE)
            break

def ensure_gta_samples():
    """Generate 3 lightweight local GTA-themed vertical sample clips."""
    samples = [
        ("clips/gta_sample_1.mp4", "#1b0636", "#ff2a85", "#00f0ff", "VICE CITY NIGHT RUN"),
        ("clips/gta_sample_2.mp4", "#2b0924", "#ff7b00", "#facc15", "HIGH SPEED CHASE"),
        ("clips/gta_sample_3.mp4", "#081c3a", "#a855f7", "#38bdf8", "MISSION PASSED +99"),
    ]
    font_opt = f":fontfile={FONT_FILE}" if os.path.exists(FONT_FILE) else ""
    for path, bg, accent, road_glow, label in samples:
        if os.path.exists(path) and os.path.getsize(path) > 5000:
            continue
        try:
            vf = (
                f"drawbox=x=0:y=0:w=540:h=520:color={bg}:t=fill,"
                f"drawbox=x=110:y=210:w=320:h=190:color={accent}@0.85:t=fill,"
                f"drawbox=x=40:y=320:w=85:h=200:color=#09090b:t=fill,"
                f"drawbox=x=145:y=270:w=95:h=250:color=#09090b:t=fill,"
                f"drawbox=x=295:y=250:w=105:h=270:color=#09090b:t=fill,"
                f"drawbox=x=420:y=310:w=80:h=210:color=#09090b:t=fill,"
                f"drawbox=x=0:y=520:w=540:h=440:color=#09090b:t=fill,"
                f"drawbox=x=0:y=520:w=540:h=6:color={road_glow}:t=fill,"
                f"drawbox=x='mod(t*280,540)':y=710:w=120:h=14:color=#facc15:t=fill,"
                f"drawbox=x='mod(t*280+270,540)':y=710:w=120:h=14:color=#facc15:t=fill,"
                f"drawtext=text='GTA VI • {label}'{font_opt}:fontcolor=white:fontsize=24:"
                f"box=1:boxcolor=black@0.65:boxborderw=10:x=(w-text_w)/2:y=120"
            )
            subprocess.run([
                FFMPEG_PATH, "-y", "-f", "lavfi",
                "-i", "color=c=#09090b:s=540x960:d=5:r=24",
                "-vf", vf,
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                path
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        except Exception:
            pass

ensure_gta_samples()

class VideoRequest(BaseModel):
    url: str
    num_clips: int = 20
    aspect_ratio: str = "9:16"

def extract_video_id(url: str):
    match = re.search(r"(?:v=|\/|live\/)([0-9A-Za-z_-]{11})", url)
    return match.group(1) if match else None

def get_transcript(video_id: str):
    try:
        ytt_api = YouTubeTranscriptApi()
        transcript = ytt_api.fetch(video_id, languages=['en', 'hi'])
        return [
            {"start": float(s.start), "duration": float(getattr(s, "duration", 3.0)), "text": str(s.text)}
            for s in transcript
        ]
    except Exception:
        transcript = YouTubeTranscriptApi.get_transcript(video_id, languages=['en', 'hi'])
        return [
            {"start": float(s["start"]), "duration": float(s.get("duration", 3.0)), "text": str(s["text"])}
            for s in transcript
        ]

def get_video_duration(video_path: str) -> float:
    res = subprocess.run([FFMPEG_PATH, "-i", video_path], capture_output=True, text=True)
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", res.stderr)
    if match:
        h, m, s = float(match.group(1)), float(match.group(2)), float(match.group(3))
        return h * 3600 + m * 60 + s
    return 0.0

def format_ass_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = min(99, int(round((sec - int(sec)) * 100)))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

def build_ass_subtitles(transcript_data: list, start_sec: float, end_sec: float, hook_title: str, ass_path: str, aspect_ratio: str = "9:16"):
    clip_len = max(1.0, float(end_sec - start_sec))
    dialogues = []

    if aspect_ratio == "16:9":
        play_x, play_y, font_size, margin_v, chunk_size = 1280, 720, 52, 65, 5
    elif aspect_ratio == "1:1":
        play_x, play_y, font_size, margin_v, chunk_size = 1080, 1080, 56, 120, 4
    else:
        play_x, play_y, font_size, margin_v, chunk_size = 608, 1080, 52, 185, 3

    for idx, item in enumerate(transcript_data):
        t_start = item["start"]
        t_end = t_start + max(0.8, item.get("duration", 2.5))
        if idx + 1 < len(transcript_data):
            next_start = transcript_data[idx + 1]["start"]
            if next_start > t_start:
                t_end = min(t_end, next_start)

        if t_end <= start_sec or t_start >= end_sec:
            continue

        rel_start = max(0.0, t_start - start_sec)
        rel_end = min(clip_len, t_end - start_sec)
        if rel_end - rel_start < 0.25:
            continue

        clean_text = re.sub(r"\[.*?\]|\(.*?\)", "", item["text"])
        clean_text = clean_text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ").strip()
        words = clean_text.split()
        if not words:
            continue

        chunks = [" ".join(words[i:i + chunk_size]).upper() for i in range(0, len(words), chunk_size)]
        step = (rel_end - rel_start) / len(chunks)

        for c_i, chunk_text in enumerate(chunks):
            c_start = rel_start + c_i * step
            c_end = rel_start + (c_i + 1) * step
            color_tag = r"{\c&H0000FFFF&}" if c_i % 2 == 1 else r"{\c&H00FFFFFF&}"
            dialogues.append(
                f"Dialogue: 0,{format_ass_time(c_start)},{format_ass_time(c_end)},Default,,0,0,0,,{color_tag}{chunk_text}"
            )

    if not dialogues:
        safe_title = re.sub(r"[\\{}\n]", " ", hook_title).strip().upper()[:45]
        dialogues.append(
            f"Dialogue: 0,0:00:00.20,{format_ass_time(min(4.0, clip_len))},Default,,0,0,0,,{{\\c&H0000FFFF&}}{safe_title}"
        )

    ass_content = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {play_x}
PlayResY: {play_y}
WrapStyle: 1

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,{font_size},&H00FFFFFF,&H0000FFFF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,4,2,2,36,36,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""" + "\n".join(dialogues) + "\n"

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(ass_content)

@app.get("/")
def home():
    return FileResponse("index.html")

@app.post("/api/clip")
def create_clips(req: VideoRequest):
    if not GROQ_API_KEY:
        raise HTTPException(status_code=500, detail="GROQ_API_KEY is not configured on the server.")

    video_id = extract_video_id(req.url)
    if not video_id:
        raise HTTPException(status_code=400, detail="Please enter a valid YouTube video URL.")

    target_clips = max(1, min(25, int(req.num_clips)))
    ratio = req.aspect_ratio if req.aspect_ratio in ("9:16", "16:9", "1:1") else "9:16"
    ratio_tag = ratio.replace(":", "x")

    try:
        transcript_data = get_transcript(video_id)
        lines = [f"[{int(t['start'])}s] {t['text']}" for t in transcript_data]
        if len(lines) > 650:
            step = len(lines) / 650
            lines = [lines[int(i * step)] for i in range(650)]
        formatted_text = "\n".join(lines)
        if len(formatted_text) > 15000:
            formatted_text = formatted_text[:15000]
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Transcript unavailable for this video: {str(e)}")

    client = Groq(api_key=GROQ_API_KEY)
    prompt = f"""
    Analyze this YouTube transcript from start to finish and find EXACTLY {target_clips} distinct, non-overlapping viral-worthy hooks (each 25 to 55 seconds long).
    Spread them across the entire video timeline so all {target_clips} clips are unique.
    Return ONLY a valid JSON array with no extra text or markdown, like this:
    [
      {{"title": "Catchy Hook Title", "start": 45, "end": 85, "score": "95%"}}
    ]
    Transcript:
    {formatted_text}
    """
    try:
        models = [
            m.id for m in client.models.list().data
            if not any(x in m.id.lower() for x in ["whisper", "guard", "tts", "embed", "playai"])
        ]
        active_model = models[0]
        chat_completion = client.chat.completions.create(
            messages=[{"role": "user", "content": prompt}],
            model=active_model,
        )
        raw_text = chat_completion.choices[0].message.content.strip()
        start_idx = raw_text.find("[")
        end_idx = raw_text.rfind("]") + 1
        hooks = json.loads(raw_text[start_idx:end_idx])
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI hook detection failed: {str(e)}")

    video_path = f"downloads/{video_id}.mp4"
    if not os.path.exists(video_path):
        subprocess.run([
            sys.executable, "-m", "yt_dlp",
            "--ffmpeg-location", FFMPEG_PATH,
            "--concurrent-fragments", "4",
            "-f", "best[height<=720][ext=mp4]/bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
            "-o", video_path, req.url
        ], check=True)

    duration = get_video_duration(video_path)

    clean_hooks = []
    for h in hooks:
        s = max(0, int(h.get("start", 0)))
        e = int(h.get("end", s + 35))
        if e <= s:
            e = s + 35
        if duration > 0 and e > int(duration):
            e = int(duration)
        if e - s >= 8:
            clean_hooks.append({
                "title": str(h.get("title", f"Viral Highlight #{len(clean_hooks)+1}")),
                "start": s,
                "end": e,
                "score": str(h.get("score", "92%"))
            })

    if duration > 30 and len(clean_hooks) < target_clips:
        segment_len = max(15, min(40, int(duration // target_clips)))
        cursor = 0
        while len(clean_hooks) < target_clips and cursor + 10 < int(duration):
            end_t = min(int(duration), cursor + segment_len)
            clean_hooks.append({
                "title": f"Action Highlight #{len(clean_hooks) + 1}",
                "start": cursor,
                "end": end_t,
                "score": "89%"
            })
            cursor += segment_len

    clean_hooks = clean_hooks[:target_clips]

    def render_single_clip(item):
        idx, hook = item
        start = hook["start"]
        end = hook["end"]
        clip_filename = f"{video_id}_{ratio_tag}_clip_{idx+1}.mp4"
        clip_path = f"clips/{clip_filename}"
        ass_path = f"clips/sub_{video_id}_{ratio_tag}_{idx+1}.ass"

        build_ass_subtitles(transcript_data, start, end, hook["title"], ass_path, ratio)

        if ratio == "16:9":
            geom_filter = "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2"
        elif ratio == "1:1":
            geom_filter = "crop='min(iw,ih)':'min(iw,ih)',scale=1080:1080"
        else:
            geom_filter = "crop='min(iw,ih*9/16)':ih,scale=608:1080"

        try:
            vf_filter = f"{geom_filter},subtitles={ass_path}"
            subprocess.run([
                FFMPEG_PATH, "-y",
                "-ss", str(start), "-to", str(end),
                "-i", video_path,
                "-vf", vf_filter,
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-threads", "2",
                "-c:a", "aac", "-b:a", "128k",
                clip_path
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        finally:
            if os.path.exists(ass_path):
                try:
                    os.remove(ass_path)
                except Exception:
                    pass

        return {
            "title": hook["title"],
            "score": hook["score"],
            "start": start,
            "end": end,
            "aspect_ratio": ratio,
            "url": f"/clips/{clip_filename}"
        }

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(render_single_clip, enumerate(clean_hooks)))

    return {"clips": results, "aspect_ratio": ratio}

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)