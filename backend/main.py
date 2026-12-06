import os, json, uuid, shutil, subprocess, threading, time
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from google import genai
from google.genai import types
from PIL import Image, ImageDraw, ImageFont

ROOT = Path("/tmp/movies_jobs")
ROOT.mkdir(parents=True, exist_ok=True)
JOBS = {}
LOCK = threading.Lock()
app = FastAPI(title="Movies Recap Scene Matcher", version="1.0.0")
# Android WebView (file:// origin) and browser clients need cross-origin API access.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout)[-2500:])
    return p.stdout.strip()

def duration(path):
    return float(run(["ffprobe","-v","error","-show_entries","format=duration","-of","default=noprint_wrappers=1:nokey=1",str(path)]))

def make_contact_sheet(video, out, total):
    interval = max(2.0, total / 48.0)
    frames_dir = out.parent / "frames"
    frames_dir.mkdir(exist_ok=True)
    run(["ffmpeg","-y","-i",str(video),"-vf",f"fps=1/{interval},scale=240:-1","-q:v","5",str(frames_dir / "frame_%03d.jpg")])
    frames = sorted(frames_dir.glob("frame_*.jpg"))
    if not frames:
        raise RuntimeError("ဗီဒီယိုမှ ရုပ်ပုံ frame မရပါ။")
    thumb_w, thumb_h, label_h, cols = 240, 150, 28, 6
    rows = (len(frames)+cols-1)//cols
    sheet = Image.new("RGB",(cols*thumb_w,rows*(thumb_h+label_h)), "white")
    draw = ImageDraw.Draw(sheet)
    for i, path in enumerate(frames):
        img = Image.open(path).convert("RGB")
        img.thumbnail((thumb_w,thumb_h))
        x=(i%cols)*thumb_w; y=(i//cols)*(thumb_h+label_h)
        sheet.paste(img,(x,y))
        t=i*interval
        draw.rectangle((x,y+thumb_h,x+thumb_w,y+thumb_h+label_h),fill="#101827")
        draw.text((x+6,y+thumb_h+6),f"Frame {i+1} | {t:.1f}s",fill="white")
    sheet.save(out,quality=88)
    return [{"frame":i+1,"time":round(i*interval,2)} for i in range(len(frames))]

def gemini_plan(audio, sheet, frame_index, video_len, audio_len):
    key=os.getenv("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("Server မှာ GEMINI_API_KEY မထည့်ရသေးပါ။ Render Environment မှာ Gemini API Key ထည့်ရန်လိုသည်။")
    client=genai.Client(api_key=key)
    af=client.files.upload(file=str(audio))
    prompt=f"""
You are an expert movie recap editor. Analyze the attached Burmese narration audio and the contact sheet from a Chinese movie.
Video duration: {video_len:.2f} seconds. Narration duration: {audio_len:.2f} seconds.
The contact sheet has numbered frames with timestamps printed under each image. Frame index: {json.dumps(frame_index,ensure_ascii=False)}.
Listen to the narration, understand its meaning, divide it into sequential narration segments of roughly 4 to 12 seconds (shorter when needed), and match each segment to the most relevant visual moment in the movie.
Return ONLY valid JSON with this exact shape:
{{"segments":[{{"audio_start":0.0,"audio_end":6.0,"video_time":18.0,"reason":"short explanation in Burmese"}}]}}
Requirements:
- audio_start/audio_end cover the entire narration continuously from 0 to {audio_len:.2f}, with no gaps or overlaps.
- video_time is the timestamp of the best matching frame; choose only times represented by the contact sheet.
- Keep the original narration order. Pick visually relevant shots, not simply chronological order.
- Do not invent scenes not visible in the contact sheet.
- Each segment should normally be 4-12 seconds, with the last segment adjusted to end at {audio_len:.2f}.
- Use concise Burmese reasons.
"""
    response=client.models.generate_content(
      model=os.getenv("GEMINI_MODEL","gemini-2.5-flash"),
      contents=[prompt,af,Image.open(sheet)],
      config=types.GenerateContentConfig(response_mime_type="application/json",temperature=0.2)
    )
    data=json.loads(response.text)
    segments=data.get("segments",[])
    if not segments: raise RuntimeError("AI က ဇာတ်ကြောင်းနဲ့ကိုက်ညီတဲ့ ရုပ်ကွက်အစီအစဉ် မထုတ်ပေးနိုင်ပါ။")
    return segments

def build_output(video,audio,segments,video_len,audio_len,out):
    parts=[]
    cursor=0.0
    for i,s in enumerate(segments):
        a0=max(cursor,float(s.get("audio_start",cursor)))
        a1=min(audio_len,float(s.get("audio_end",audio_len)))
        if a1<=a0: continue
        d=a1-a0
        vt=max(0.0,min(video_len-0.15,float(s.get("video_time",0))))
        start=max(0.0,min(video_len-d,vt-d/2))
        if start+d>video_len: start=max(0.0,video_len-d)
        clip=out.parent/f"clip_{i:03d}.mp4"
        run(["ffmpeg","-y","-ss",f"{start:.3f}","-i",str(video),"-t",f"{d:.3f}","-an","-vf","scale='min(1280,iw)':-2,fps=30,setsar=1","-c:v","libx264","-preset","veryfast","-crf","24","-pix_fmt","yuv420p",str(clip)])
        parts.append(clip); cursor=a1
    if not parts: raise RuntimeError("တည်းဖြတ်ရန် ရုပ်ကွက် မရရှိပါ။")
    concat=out.parent/"concat.txt"
    concat.write_text("\n".join("file '"+str(p).replace("'","'\\''")+"'" for p in parts),encoding="utf-8")
    silent=out.parent/"silent.mp4"
    run(["ffmpeg","-y","-f","concat","-safe","0","-i",str(concat),"-c","copy",str(silent)])
    run(["ffmpeg","-y","-i",str(silent),"-i",str(audio),"-map","0:v:0","-map","1:a:0","-c:v","copy","-c:a","aac","-b:a","192k","-shortest","-movflags","+faststart",str(out)])
    return out

def process_job(job_id, video, audio, folder, mode):
    try:
        with LOCK: JOBS[job_id].update(status="processing",stage="ဗီဒီယိုကို စစ်ဆေးနေသည်…")
        vlen=duration(video); alen=duration(audio)
        if vlen<1 or alen<1: raise RuntimeError("ဗီဒီယို သို့မဟုတ် အသံကြာချိန် မမှန်ပါ။")
        sheet=folder/"contact_sheet.jpg"
        with LOCK: JOBS[job_id]["stage"]="ရုပ်ကွက်များကို ခွဲထုတ်နေသည်…"
        frames=make_contact_sheet(video,sheet,vlen)
        with LOCK: JOBS[job_id]["stage"]="ဇာတ်ကြောင်းအသံနှင့် ရုပ်ကွက်များကို AI ဖြင့် နှိုင်းယှဉ်နေသည်…"
        segments=gemini_plan(audio,sheet,frames,vlen,alen)
        if mode=="chronological":
            segments=sorted(segments,key=lambda x:float(x.get("audio_start",0)))
            for i,s in enumerate(segments):
                s["video_time"]=min(vlen-0.1,max(0,(float(s.get("audio_start",0))/max(alen,0.1))*vlen))
        with LOCK: JOBS[job_id]["stage"]="ကိုက်ညီသော ရုပ်ကွက်များကို ဖြတ်တောက်ပြီး MP4 ထုတ်နေသည်…"
        out=folder/"Myanmar_Recap.mp4"
        build_output(video,audio,segments,vlen,alen,out)
        with LOCK: JOBS[job_id].update(status="completed",stage="ပြီးပါပြီ။",download_url=f"/api/download/{job_id}",segments=segments)
    except Exception as e:
        with LOCK: JOBS[job_id].update(status="failed",stage="မအောင်မြင်ပါ",error=str(e))

@app.api_route("/", methods=["GET","HEAD"])
@app.get("/health")
def health(): return {"status":"ok","service":"movies-recap-scene-matcher"}

@app.post("/api/process")
async def start_process(video: UploadFile=File(...), narration: UploadFile=File(...), mode: str=Form("semantic")):
    if not (video.content_type or "").startswith("video/"): raise HTTPException(400,"ဗီဒီယိုဖိုင် မှန်ကန်စွာရွေးပါ။")
    if not (narration.content_type or "").startswith("audio/"): raise HTTPException(400,"အသံဖိုင် မှန်ကန်စွာရွေးပါ။")
    jid=uuid.uuid4().hex
    folder=ROOT/jid; folder.mkdir(parents=True)
    vp=folder/"input_video"; ap=folder/"narration_audio"
    for upload,path,limit in [(video,vp,1024*1024*1024),(narration,ap,500*1024*1024)]:
        size=0
        with path.open("wb") as f:
            while True:
                chunk=await upload.read(1024*1024)
                if not chunk: break
                size+=len(chunk)
                if size>limit: shutil.rmtree(folder,ignore_errors=True); raise HTTPException(413,"ဖိုင်အရွယ်အစား ကန့်သတ်ချက် ကျော်နေပါသည်။")
                f.write(chunk)
    with LOCK: JOBS[jid]={"status":"queued","stage":"တန်းစီနေသည်…","error":None}
    threading.Thread(target=process_job,args=(jid,vp,ap,folder,mode),daemon=True).start()
    return {"job_id":jid,"status_url":f"/api/status/{jid}"}

@app.get("/api/status/{job_id}")
def job_status(job_id:str):
    with LOCK: item=JOBS.get(job_id)
    if not item: raise HTTPException(404,"လုပ်ငန်းစဉ် မတွေ့ပါ။")
    return item

@app.get("/api/download/{job_id}")
def download(job_id:str):
    path=ROOT/job_id/"Myanmar_Recap.mp4"
    if not path.exists(): raise HTTPException(404,"MP4 မပြီးသေးပါ။")
    return FileResponse(path,media_type="video/mp4",filename="Myanmar_Recap.mp4")
