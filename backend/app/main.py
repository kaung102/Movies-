from __future__ import annotations
import os, uuid, shutil, subprocess, json, asyncio, base64, gc
from pathlib import Path
import httpx, edge_tts
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, BackgroundTasks
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool
from faster_whisper import WhisperModel

BASE = Path(__file__).resolve().parent.parent
WORK = Path(os.getenv("WORK_DIR", str(BASE / "work"))).resolve()
WORK.mkdir(parents=True, exist_ok=True)
app = FastAPI(title="Myanmar AI Dubbing Studio API", version="0.3.1")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["GET","POST","OPTIONS"], allow_headers=["*"])
_model = None
JOBS: dict[str, dict] = {}
VOICES = {"thiha":"my-MM-ThihaNeural", "nilar":"my-MM-NilarNeural"}

def run(cmd: list[str]) -> None:
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode: raise RuntimeError((p.stderr or p.stdout)[-3000:])

def whisper_model():
    global _model
    if _model is None:
        _model = WhisperModel(os.getenv("WHISPER_MODEL", "tiny"), device="cpu", compute_type="int8", cpu_threads=1, num_workers=1)
    return _model

async def narrate(text: str, style: str, target_seconds: float, shorten: bool=False, scene_frames: list[tuple[float, Path]] | None=None) -> str:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Server တွင် GEMINI_API_KEY မသတ်မှတ်ရသေးပါ။")
    timing_instruction = (f"The narration must fit naturally within about {target_seconds:.1f} seconds at a normal speaking pace. Prioritize the key visible actions in this time window. " + ("Shorten more aggressively while preserving the main events and their order; remove repetition and minor detail, never add facts. " if shorten else "Be concise but complete; do not rush or pad with silence. "))
    visual_instruction = ("Video frames from this exact time window are attached in chronological order with timestamps. Inspect what is visibly happening and anchor the narration to those shots. Keep the transcript's plot facts and chronology, but choose wording and emphasis that match the visible action. Do not invent visual details, characters, actions, emotions, or events that are not supported by the transcript or frames. If a detail is unclear, leave it out. " if scene_frames else "")
    prompt = f"""You are a professional Burmese movie recap narrator. Rewrite the Chinese transcript into natural spoken Burmese third-person narration, not dialogue dubbing and not a literal line-by-line translation. Preserve the key events, names, cause/effect and order. Do not invent events. {visual_instruction}{timing_instruction} Use Myanmar script only. No headings, notes, quotes or stage directions. Style: {style}. Transcript:
{text}"""
    parts = [{"text": prompt}]
    for timestamp, frame_path in (scene_frames or []):
        parts.append({"text": f"Video frame at {timestamp:.1f} seconds:"})
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(frame_path.read_bytes()).decode("ascii")}})
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    async with httpx.AsyncClient(timeout=120) as client:
        r = await client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            json={
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"temperature": 0.25, "maxOutputTokens": 4096}
            }
        )
        r.raise_for_status()
        data = r.json()
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        result = "".join(p.get("text", "") for p in parts).strip()
        if not result:
            raise RuntimeError("Gemini မှ စာသားပြန်မရပါ။")
        return result

async def make_tts(text: str, voice: str, out: Path, rate: str="+0%", pitch: str="+0Hz"):
    last_error = None
    for attempt in range(3):
        try:
            out.unlink(missing_ok=True)
            await edge_tts.Communicate(text, VOICES[voice], rate=rate, pitch=pitch).save(str(out))
            if out.exists() and out.stat().st_size > 1024:
                return
            raise RuntimeError("Edge TTS မှ အသံဒေတာ မရရှိပါ။")
        except Exception as e:
            last_error = e
            out.unlink(missing_ok=True)
            if attempt < 2:
                await asyncio.sleep(2 * (attempt + 1))
    raise RuntimeError(f"မြန်မာအသံထုတ်ရာတွင် ၃ ကြိမ်ကြိုးစားပြီး မအောင်မြင်ပါ: {last_error}")

def duration(path: Path) -> float:
    p=subprocess.run(["ffprobe","-v","error","-show_entries","format=duration","-of","default=noprint_wrappers=1:nokey=1",str(path)],capture_output=True,text=True)
    if p.returncode: raise RuntimeError(p.stderr)
    return float(p.stdout.strip())

def extract_video_frames(src: Path, job: Path, total: float) -> list[tuple[float, Path]]:
    # Sample at most 24 smaller frames to reduce FFmpeg and image payload memory on 512 MiB instances.
    interval = max(6.0, total / 24.0)
    pattern = job / "scene_%03d.jpg"
    run(["ffmpeg", "-threads", "1", "-y", "-i", str(src), "-vf", f"fps=1/{interval:.3f},scale=320:-2", "-q:v", "10", "-frames:v", "24", str(pattern)])
    frames = [(index * interval, path) for index, path in enumerate(sorted(job.glob("scene_*.jpg")))]
    if not frames:
        raise RuntimeError("ဗီဒီယိုမြင်ကွင်းပုံရိပ်များကို မဖတ်နိုင်ပါ။")
    return frames


def frames_for_window(frames: list[tuple[float, Path]], start: float, end: float, limit: int = 4) -> list[tuple[float, Path]]:
    candidates = [item for item in frames if start <= item[0] < end]
    if not candidates:
        midpoint = (start + end) / 2.0
        candidates = [min(frames, key=lambda item: abs(item[0] - midpoint))]
    if len(candidates) <= limit:
        return candidates
    indexes = [round(i * (len(candidates) - 1) / (limit - 1)) for i in range(limit)]
    return [candidates[index] for index in indexes]

@app.get("/")
def root(): return {"ok":True,"service":"Myanmar AI Dubbing Studio API","health":"/health"}

@app.get("/health")
def health(): return {"ok":True,"service":"Myanmar AI Dubbing Studio","voices":list(VOICES)}



@app.post("/api/sync")
async def sync_video_audio(background_tasks: BackgroundTasks, video: UploadFile=File(...), narration: UploadFile=File(...)):
    """Match a separately supplied narration track to semantically relevant movie shots."""
    vname=(video.filename or "movie.mp4").lower()
    aname=(narration.filename or "narration.mp3").lower()
    if not vname.endswith((".mp4",".mov",".mkv",".webm")):
        raise HTTPException(400,"MP4, MOV, MKV သို့မဟုတ် WEBM ဗီဒီယိုသာ ထည့်ပါ။")
    if not aname.endswith((".mp3",".wav",".m4a",".aac",".ogg",".flac",".webm")):
        raise HTTPException(400,"MP3, WAV, M4A, AAC, OGG သို့မဟုတ် FLAC အသံဖိုင်သာ ထည့်ပါ။")
    active_ids={job_id for job_id,item in JOBS.items() if item.get("status")=="processing"}
    for old_job in list(WORK.iterdir()):
        if old_job.is_dir() and old_job.name not in active_ids:
            shutil.rmtree(old_job,ignore_errors=True)
            JOBS.pop(old_job.name,None)
    job=WORK/uuid.uuid4().hex
    job.mkdir(parents=True)
    src=job/("movie"+Path(vname).suffix)
    audio=job/("narration"+Path(aname).suffix)
    try:
        for upload,dest in ((video,src),(narration,audio)):
            with dest.open("wb") as out:
                while chunk:=await upload.read(1024*1024):
                    out.write(chunk)
    except Exception:
        shutil.rmtree(job,ignore_errors=True)
        raise
    JOBS[job.name]={"status":"processing","stage":"Video နဲ့ မြန်မာဇာတ်ကြောင်းအသံကို လက်ခံပြီးပါပြီ","error":None,"download_url":None}
    background_tasks.add_task(process_sync_job,job,src,audio)
    return {"ok":True,"job_id":job.name,"status_url":f"/api/status/{job.name}"}


async def choose_matching_frames(chunks: list[dict], frames: list[tuple[float, Path]]) -> list[int]:
    key=os.getenv("GEMINI_API_KEY","").strip()
    if not key:
        raise RuntimeError("Server တွင် GEMINI_API_KEY မသတ်မှတ်ရသေးပါ။")
    prompt = (
        "You are selecting movie shots for a Burmese movie-recap voiceover. "
        "Each narration item is a spoken Burmese story segment. Each attached image is a sampled frame "
        "from the source movie, with its original timestamp. For every narration item, select the single "
        "frame whose visible scene best illustrates that narration's meaning. Match actions, characters, "
        "objects and setting; do not select merely the nearest timestamp. Preserve narration order, but "
        "the chosen source timestamps may move forward or backward because recap editing can reorder shots. "
        "Never invent what is shown. If uncertain, choose the closest visual match. "
        "Return ONLY valid JSON in this exact shape: {\"matches\":[{\"chunk\":0,\"frame\":0}]}. "
        "Include exactly one match for every chunk. Frame indices are zero-based.\n\n"
        "Narration segments:\n" +
        json.dumps([{"chunk":i,"text":c["text"],"duration_seconds":round(c["end"]-c["start"],2)} for i,c in enumerate(chunks)],ensure_ascii=False)
    )
    parts=[{"text":prompt}]
    for i,(timestamp,path) in enumerate(frames):
        parts.append({"text":f"Frame index {i}; original movie timestamp {timestamp:.2f} seconds."})
        parts.append({"inline_data":{"mime_type":"image/jpeg","data":base64.b64encode(path.read_bytes()).decode("ascii")}})
    model=os.getenv("GEMINI_MODEL","gemini-2.5-flash")
    async with httpx.AsyncClient(timeout=180) as client:
        response=await client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key":key,"Content-Type":"application/json"},
            json={"contents":[{"role":"user","parts":parts}],"generationConfig":{"temperature":0.1,"responseMimeType":"application/json","maxOutputTokens":2048}}
        )
        response.raise_for_status()
        data=response.json()
    text_out="".join(p.get("text","") for p in data.get("candidates",[{}])[0].get("content",{}).get("parts",[])).strip()
    parsed=json.loads(text_out)
    matches=parsed.get("matches",[])
    selected=[None]*len(chunks)
    for item in matches:
        ci=int(item["chunk"]); fi=int(item["frame"])
        if 0<=ci<len(chunks) and 0<=fi<len(frames):
            selected[ci]=fi
    if any(x is None for x in selected):
        raise RuntimeError("AI မှ ရုပ်ကွက်ရွေးချယ်မှု မပြည့်စုံပါ။ ထပ်မံကြိုးစားပါ။")
    return [int(x) for x in selected]


async def process_sync_job(job: Path, src: Path, audio: Path):
    try:
        JOBS[job.name]["stage"]="Video နဲ့ အသံဖိုင်ကြာချိန် စစ်ဆေးနေသည်"
        total=duration(src)
        audio_total=duration(audio)
        if total<=0 or audio_total<=0:
            raise RuntimeError("Video သို့မဟုတ် အသံဖိုင်ကြာချိန် မမှန်ပါ။")
        JOBS[job.name]["stage"]="မြန်မာဇာတ်ကြောင်းအသံကို စာသားနဲ့ အချိန်အဖြစ် ခွဲနေသည်"
        wav=job/"narration.wav"
        run(["ffmpeg","-threads","1","-y","-i",str(audio),"-vn","-ac","1","-ar","16000","-threads","1",str(wav)])
        def transcribe_voice(path: str):
            global _model
            model=whisper_model()
            try:
                segments,info=model.transcribe(path,language="my",vad_filter=True,beam_size=1,best_of=1,condition_on_previous_text=False)
                rows=[{"start":float(s.start),"end":float(s.end),"text":s.text.strip()} for s in segments if s.text.strip()]
                return rows
            finally:
                _model=None
                del model
                gc.collect()
        speech=await run_in_threadpool(transcribe_voice,str(wav))
        if not speech:
            raise RuntimeError("အသံထဲမှ မြန်မာစကားပြောစာသား မတွေ့ပါ။")
        chunks=[]
        current=[]
        start=speech[0]["start"]
        for seg in speech:
            if current and (seg["end"]-start>10 or seg["start"]-current[-1]["end"]>1.2):
                chunks.append({"start":start,"end":current[-1]["end"],"text":" ".join(x["text"] for x in current)})
                current=[]; start=seg["start"]
            if not current: start=seg["start"]
            current.append(seg)
        if current:
            chunks.append({"start":start,"end":current[-1]["end"],"text":" ".join(x["text"] for x in current)})
        JOBS[job.name]["stage"]="Movie ရုပ်ကွက်တွေကို အချိန်လိုက် ဖတ်ရှုနေသည်"
        frames=await run_in_threadpool(extract_video_frames,src,job,total)
        JOBS[job.name]["stage"]="ဇာတ်ကြောင်းအဓိပ္ပာယ်နဲ့ ကိုက်ညီတဲ့ ရုပ်ကွက်တွေကို AI ရွေးနေသည်"
        selected=await choose_matching_frames(chunks,frames)
        JOBS[job.name]["stage"]="ရွေးထားတဲ့ ရုပ်ကွက်တွေကို အသံအချိန်နဲ့ တစ်ထပ်တည်း ညှိနေသည်"
        concat_list=job/"concat.txt"
        entries=[]
        for i,(chunk,frame_index) in enumerate(zip(chunks,selected)):
            seg_start=max(0.0,chunk["start"])
            seg_end=min(audio_total,chunk["end"])
            seg_len=max(0.25,seg_end-seg_start)
            movie_start=max(0.0,min(frames[frame_index][0],max(0.0,total-seg_len)))
            out=job/f"matched_{i:03d}.mp4"
            run(["ffmpeg","-threads","1","-y","-ss",f"{movie_start:.3f}","-i",str(src),"-ss",f"{seg_start:.3f}","-i",str(wav),"-t",f"{seg_len:.3f}","-map","0:v:0","-map","1:a:0","-vf","scale=trunc(iw/2)*2:trunc(ih/2)*2","-c:v","libx264","-preset","ultrafast","-crf","24","-c:a","aac","-b:a","128k","-shortest","-threads","1",str(out)])
            entries.append(f"file '{out.as_posix()}'")
        concat_list.write_text("\n".join(entries)+"\n",encoding="utf-8")
        result_file=job/"Myanmar_Dubbed.mp4"
        run(["ffmpeg","-threads","1","-y","-f","concat","-safe","0","-i",str(concat_list),"-c","copy","-movflags","+faststart",str(result_file)])
        result={"ok":True,"job_id":job.name,"download_url":f"/api/download/{job.name}","narration_segments":len(chunks),"matched_scenes":len(selected),"note":"အသံဖိုင်ကို မူရင်းအတိုင်းထားပြီး အဓိပ္ပာယ်ကိုက်ညီသော ရုပ်ကွက်များကို ရွေးချယ်တည်းဖြတ်ထားသည်။"}
        JOBS[job.name].update({"status":"completed","stage":"ပြီးပါပြီ","download_url":result["download_url"],"result":result})
    except httpx.HTTPStatusError as e:
        JOBS[job.name].update({"status":"failed","stage":"AI API အမှား","error":f"AI API error: {e.response.text[:1000]}"})
        shutil.rmtree(job,ignore_errors=True)
    except Exception as e:
        JOBS[job.name].update({"status":"failed","stage":"လုပ်ဆောင်မှု မအောင်မြင်ပါ","error":str(e)})
        shutil.rmtree(job,ignore_errors=True)


@app.post("/api/process")
async def process_video(background_tasks: BackgroundTasks, video: UploadFile=File(...), voice: str=Form("thiha"), style: str=Form("cinematic"), delivery: str=Form("normal")):
    if voice not in VOICES: raise HTTPException(400,"မသိသောအသံရွေးချယ်မှု")
    if not (video.filename or "").lower().endswith((".mp4",".mov",".mkv",".webm")): raise HTTPException(400,"MP4, MOV, MKV သို့မဟုတ် WEBM ဖိုင်သာ ထည့်ပါ။")
    if delivery not in {"slow","normal","energetic"}: raise HTTPException(400,"မသိသော အသံပြောနှုန်းရွေးချယ်မှု")
    # A new upload starts a new retention cycle: keep active jobs, remove older finished/failed outputs.
    active_ids={job_id for job_id,item in JOBS.items() if item.get("status")=="processing"}
    for old_job in list(WORK.iterdir()):
        if old_job.is_dir() and old_job.name not in active_ids:
            shutil.rmtree(old_job,ignore_errors=True)
            JOBS.pop(old_job.name,None)
    job=WORK/uuid.uuid4().hex
    job.mkdir(parents=True)
    srcfile=job/("input"+Path(video.filename or "video.mp4").suffix.lower())
    try:
        with srcfile.open("wb") as f:
            while chunk:=await video.read(1024*1024): f.write(chunk)
    except Exception:
        shutil.rmtree(job,ignore_errors=True)
        raise
    JOBS[job.name]={"status":"processing","stage":"ဗီဒီယို Upload ပြီးပါပြီ၊ AI စတင်နေသည်","error":None,"download_url":None}
    background_tasks.add_task(process_job,job,srcfile,voice,style,delivery)
    return {"ok":True,"job_id":job.name,"status_url":f"/api/status/{job.name}"}

async def process_job(job: Path, src: Path, voice: str, style: str, delivery: str):
    try:
        rate,pitch={"slow":("-8%","-2Hz"),"normal":("+0%","+0Hz"),"energetic":("+8%","+2Hz")}[delivery]
        JOBS[job.name]["stage"]="ဗီဒီယိုအသံကို ထုတ်ယူနေသည်"
        wav=job/"source.wav"
        check=subprocess.run(["ffprobe","-v","error","-select_streams","a:0","-show_entries","stream=index","-of","csv=p=0",str(src)],capture_output=True,text=True)
        if check.returncode or not check.stdout.strip(): raise RuntimeError("ဗီဒီယိုထဲတွင် အသံလမ်းကြောင်း မတွေ့ပါ။")
        run(["ffmpeg","-threads","1","-y","-i",str(src),"-vn","-ac","1","-ar","16000","-threads","1",str(wav)])
        JOBS[job.name]["stage"]="တရုတ်အသံ AI Model ကို ပြင်ဆင်နေသည်"
        def transcribe_sync(audio_path: str):
            global _model
            model=whisper_model()
            try:
                segments,info=model.transcribe(audio_path,language="zh",vad_filter=False,beam_size=1,best_of=1,condition_on_previous_text=False)
                items=[{"start":float(s.start),"end":float(s.end),"text":s.text.strip()} for s in segments if s.text.strip()]
                detected_language=info.language
                return detected_language, items
            finally:
                # Whisper is only needed for transcription. Release its large native memory
                # before Gemini, TTS and FFmpeg stages run on the 512 MiB Render instance.
                _model=None
                del model
                gc.collect()
        JOBS[job.name]["stage"]="တရုတ်စကားပြောသံကို စာပြောင်းနေသည်"
        language,segs=await run_in_threadpool(transcribe_sync,str(wav))
        if not segs: raise RuntimeError("တရုတ်စကားပြောသံ မတွေ့ပါ။")
        groups=[]; cur=[]; start=segs[0]["start"]
        for s in segs:
            if cur and s["end"]-start>22: groups.append(cur); cur=[]; start=s["start"]
            cur.append(s)
        if cur: groups.append(cur)
        total=duration(src)
        JOBS[job.name]["stage"]="ဗီဒီယိုမြင်ကွင်းတွေကို အချိန်လိုက် ခွဲခြမ်းစိတ်ဖြာနေသည်"
        video_frames=await run_in_threadpool(extract_video_frames,src,job,total)
        JOBS[job.name]["stage"]="မြင်ကွင်းနဲ့ကိုက်ညီတဲ့ မြန်မာ Movies Recap အသံထုတ်နေသည်"
        pieces=[]
        for i,g in enumerate(groups):
            scene_start=float(g[0]["start"])
            scene_end=float(groups[i+1][0]["start"]) if i+1<len(groups) else total
            scene_window=max(1.0,scene_end-scene_start)
            target_seconds=max(1.0,scene_window*0.82)
            transcript="\n".join(x["text"] for x in g)
            window_frames=frames_for_window(video_frames,scene_start,scene_end)
            burmese=await narrate(transcript,style,target_seconds,scene_frames=window_frames)
            mp3=job/f"part_{i}.mp3"; wavpart=job/f"part_{i}.wav"
            await make_tts(burmese,voice,mp3,rate,pitch)
            run(["ffmpeg","-threads","1","-y","-i",str(mp3),"-ac","1","-ar","24000","-threads","1",str(wavpart)])
            spoken=duration(wavpart)
            # If the first draft is too long for its scene window, ask Gemini to shorten it before changing voice speed.
            if spoken>target_seconds:
                burmese=await narrate(transcript,style,target_seconds,shorten=True,scene_frames=window_frames)
                await make_tts(burmese,voice,mp3,rate,pitch)
                run(["ffmpeg","-threads","1","-y","-i",str(mp3),"-ac","1","-ar","24000","-threads","1",str(wavpart)])
                spoken=duration(wavpart)
            # Only apply a small final speed correction; keep each narration anchored to its own scene window.
            if spoken>target_seconds:
                speed=min(1.20,spoken/target_seconds)
                fitted=job/f"fitted_{i}.wav"
                run(["ffmpeg","-threads","1","-y","-i",str(wavpart),"-filter:a",f"atempo={speed:.4f}","-ac","1","-ar","24000","-threads","1",str(fitted)])
                wavpart=fitted
            pieces.append((scene_start,wavpart))
        JOBS[job.name]["stage"]="မြန်မာအသံနှင့် ဗီဒီယိုကို ပေါင်းစပ်နေသည်"
        inputs=[]; filters=[]
        for _,p in pieces: inputs += ["-i",str(p)]
        for i,(offset,_) in enumerate(pieces): filters.append(f"[{i+1}:a]adelay={int(offset*1000)}|{int(offset*1000)},volume=1.8[a{i}]")
        labels="".join(f"[a{i}]" for i in range(len(pieces)))
        filters.append(f"{labels}amix=inputs={len(pieces)}:duration=longest:normalize=0,apad,atrim=0:{total:.3f}[dub]")
        run(["ffmpeg","-threads","1","-y","-i",str(src),*inputs,"-filter_complex",";".join(filters),"-map","0:v:0","-map","[dub]","-c:v","copy","-c:a","aac","-b:a","128k","-threads","1","-shortest",str(job/"Myanmar_Dubbed.mp4")])
        (job/"transcript.json").write_text(json.dumps({"language":language,"segments":segs},ensure_ascii=False,indent=2),encoding="utf-8")

        result={"ok":True,"job_id":job.name,"download_url":f"/api/download/{job.name}","segments":len(segs),"voice":VOICES[voice],"delivery":delivery,"note":"Scene အလိုက် အသံအချိန်ညှိထားသည်။ Lip-sync မပါဝင်ပါ။"}
        JOBS[job.name].update({"status":"completed","stage":"ပြီးပါပြီ","download_url":result["download_url"],"result":result})
    except httpx.HTTPStatusError as e:
        JOBS[job.name].update({"status":"failed","stage":"AI API အမှား","error":f"AI API error: {e.response.text[:1000]}"})
        shutil.rmtree(job,ignore_errors=True)
    except Exception as e:
        JOBS[job.name].update({"status":"failed","stage":"လုပ်ဆောင်မှု မအောင်မြင်ပါ","error":str(e)})
        shutil.rmtree(job,ignore_errors=True)

@app.get("/api/status/{job_id}")
def job_status(job_id: str):
    if not job_id.isalnum(): raise HTTPException(400,"Invalid job id")
    item=JOBS.get(job_id)
    if not item: raise HTTPException(404,"လုပ်ငန်းစဉ် မတွေ့ပါ။ Server restart ဖြစ်ခဲ့နိုင်ပါသည်။")
    return item

@app.get("/api/download/{job_id}")
def download(job_id: str):
    if not job_id.isalnum(): raise HTTPException(400,"Invalid job id")
    p=WORK/job_id/"Myanmar_Dubbed.mp4"
    if not p.exists(): raise HTTPException(404,"ဖိုင်မတွေ့ပါ။")
    # Keep the completed file so the user can download it again. It is removed on the next upload.
    return FileResponse(p,media_type="video/mp4",filename="Myanmar_Dubbed.mp4")
