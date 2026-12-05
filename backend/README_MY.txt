Myanmar AI Dubbing Studio Backend

လိုအပ်ချက်: Python 3.11, FFmpeg, CPU/RAM လုံလောက်သော server, OpenRouter API key.

Run:
1) backend folder ထဲဝင်ပါ။
2) pip install -r requirements.txt
3) OPENROUTER_API_KEY ကို server environment ထဲတွင် သတ်မှတ်ပါ။
4) uvicorn app.main:app --host 0.0.0.0 --port 8000
5) /health ကိုစမ်းပါ။

Docker: docker build -t myanmar-dubbing . && docker run -p 8000:8000 -e OPENROUTER_API_KEY=... myanmar-dubbing

သတိ: API key ကို GitHub source, APK, chat ထဲ မထည့်ပါနှင့်။ Server ကို HTTPS ဖြင့် expose လုပ်ပါ။ Free-tier API များတွင် quota/rate limit ရှိနိုင်သည်။
