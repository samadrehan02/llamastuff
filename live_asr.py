import requests
import speech_recognition as sr
import time

NL_SQL_ENDPOINT = "https://89e4395a4fd7.ngrok-free.app/generate_sql"
NL_SQL_ROLE = "admin"

http = requests.Session()

def on_final_transcript(text: str):
    text = text.strip()
    if not text:
        return

    print("\n[VOICE QUERY]")
    print(text)

    try:
        r = http.post(
            NL_SQL_ENDPOINT,
            json={
                "question": text,
                "role": NL_SQL_ROLE
            },
            timeout=10
        )
        r.raise_for_status()
        data = r.json()

        if data.get("intent") != "sql":
            print("\n[NL→SQL RESPONSE]")
            print(data)
            return

        print("\n[SQL]")
        print(data["sql"])

        rows = data.get("rows")

        print("\n[RESULTS]")
        if not rows:
            print("(no rows)")
        else:
            for row in rows:
                print(row)

    except Exception as e:
        print("\n[ERROR]")
        print(e)

r = sr.Recognizer()

r.energy_threshold = 300
r.pause_threshold = 1.5
r.non_speaking_duration = 1.0
r.dynamic_energy_threshold = True

mic = sr.Microphone(sample_rate=16000)

print("Calibrating mic...")
with mic as source:
    r.adjust_for_ambient_noise(source, duration=1.0)

print("Ready. Speak queries.")

while True:
    try:
        with mic as source:
            print("\nListening...")
            audio = r.listen(
                source,
                phrase_time_limit=8  # HARD CAP
            )

        print("Processing...")
        text = r.recognize_google(audio, language="en-US")
        on_final_transcript(text)

    except sr.UnknownValueError:
        print("[No speech detected]")
    except sr.RequestError as e:
        print("[ASR ERROR]", e)
    except KeyboardInterrupt:
        print("\nExiting.")
        break