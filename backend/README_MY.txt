Myanmar AI Dubbing Studio Backend

လိုအပ်ချက်: Python 3.11, FFmpeg, CPU/RAM လုံလောက်သော server, Google Gemini API key.

Run:
1) backend folder ထဲဝင်ပါ။
2) pip install -r requirements.txt
3) GEMINI_API_KEY ကို server environment ထဲတွင် သတ်မှတ်ပါ။
4) uvicorn app.main:app --host 0.0.0.0 --port 8000
5) /health ကိုစမ်းပါ။

Environment:
- GEMINI_API_KEY: Google AI Studio မှ ရယူထားသော key (မိမိ server ထဲတွင်သာ ထည့်ရန်)
- GEMINI_MODEL: default gemini-2.5-flash
- WHISPER_MODEL: default tiny (RAM နည်းသော server များအတွက်)

Docker:
docker build -t myanmar-dubbing .
docker run -p 8000:8000 -e GEMINI_API_KEY=YOUR_KEY myanmar-dubbing

သတိ:
- API key ကို GitHub source, APK, screenshot, chat ထဲ မထည့်ပါနှင့်။
- Server ကို HTTPS ဖြင့် expose လုပ်ပါ။
- Gemini free tier တွင် model availability, rate limit နှင့် quota ကန့်သတ်ချက်များ ရှိနိုင်သည်။
- Render Free 512 MB RAM တွင် video processing အတွက် မတည်ငြိမ်နိုင်ပါ။ WHISPER_MODEL=tiny သုံးထားသော်လည်း ဗီဒီယိုအရွယ်အစား/ကြာချိန်ပေါ်မူတည်ပြီး အမှားဖြစ်နိုင်သည်။
