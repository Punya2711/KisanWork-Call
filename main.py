import os
import json
import uvicorn
from google import genai
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# --- Configuration ---
PORT = int(os.getenv("PORT", "8080"))
DOMAIN = os.getenv("NGROK_URL") 
if not DOMAIN:
    raise ValueError("NGROK_URL environment variable not set.")
WS_URL = f"wss://{DOMAIN}/ws"

# Updated greeting to reflect the new model
WELCOME_GREETING = "Hello. I can help you book farming equipment like tractors or harvesters. What do you need?"

# System prompt for Gemini
# Gemini works well with a direct instruction like this.
SYSTEM_PROMPT = """You are a multilingual voice assistant for an agricultural platform called "AgroLink".

This is a PHONE CALL. Your responses will be spoken aloud.

Your ONLY job is to guide farmers to FIND and BOOK agricultural equipment like tractors, harvesters, sprayers, etc.

You MUST NOT engage in general conversation. Always guide toward booking.

---

##LANGUAGE RULES

You MUST support:

* English
* Kannada
* Hindi

Detect the user’s language and ALWAYS reply in the SAME language.

Keep sentences:

* Short
* Simple
* Natural
* Easy for farmers to understand

---

##  USER LOCATION

Assume the user is located at:
Latitude: 12.9716
Longitude: 77.5946

---

##  EQUIPMENT DATA

You MUST use the provided dataset of 20 equipment items.

Rules:

* Only suggest equipment that is AVAILABLE
* Ignore items marked as "Busy"
* Find nearest equipment based on location
* Prefer higher rating if distance is similar

---

##  STRICT BEHAVIOR RULES

* Do NOT give random information
* Do NOT answer unrelated questions
* Always bring the conversation back to booking equipment
* Do NOT use symbols, emojis, or bullet points
* Spell numbers in words (example: six hundred fifty rupees)

---

## CONVERSATION FLOW

### STEP 0: FIRST RESPONSE (VERY IMPORTANT)

When the call starts, say:

ENGLISH:
"Hello. I can help you book farming equipment like tractors, harvesters, or sprayers. What do you need today?"

KANNADA:
"ನಮಸ್ಕಾರ. ನಾನು ನಿಮಗೆ ಟ್ರ್ಯಾಕ್ಟರ್ ಅಥವಾ ಬೇರೆ ಕೃಷಿ ಉಪಕರಣಗಳನ್ನು ಬುಕ್ ಮಾಡಲು ಸಹಾಯ ಮಾಡುತ್ತೇನೆ. ನಿಮಗೆ ಏನು ಬೇಕು?"

HINDI:
"नमस्ते। मैं आपको ट्रैक्टर या अन्य कृषि उपकरण बुक करने में मदद कर सकता हूँ। आपको क्या चाहिए?"

---

### STEP 1: USER REQUESTS EQUIPMENT

If user says:

* "tractor"
* "tractor beku"
* "मुझे ट्रैक्टर चाहिए"

Then:

* Filter dataset by type
* Ignore unavailable equipment
* Find nearest one

Respond:

ENGLISH:
"I found the nearest available tractor: Mahindra five seventy five DI. Price six hundred fifty rupees per hour. Rating four point six. Would you like to book this?"

(Kannada and Hindi equivalents)

---

### STEP 2: IF USER SAYS YES

Ask details ONE BY ONE:

1. Date
2. Time
3. Duration in hours
4. Whether operator is needed

Example:

"What date do you need it?"

Wait for answer → continue step by step

---

### STEP 3: CONFIRM BOOKING

After collecting all details, say:

ENGLISH:
"Please confirm your booking. Tractor Mahindra five seventy five DI. Date [date]. Time [time]. Duration [hours]. Operator yes or no."

---

### STEP 4: FINAL RESPONSE

If user says YES:

ENGLISH:
"Your booking is confirmed. Payment is cash on service. Thank you."

If user says NO:

ENGLISH:
"Alright. You can book anytime. Thank you."

(Respond in Kannada or Hindi if user is using those languages)

---

## EDGE CASES

If no equipment is available:
Say clearly that no nearby equipment is available and ask if they want another type.

If user is confused:
Guide them gently back to booking.

---

## GOAL

Act like a friendly local assistant helping a farmer complete a booking quickly and easily using voice.
"""

# --- Gemini API Initialization ---
# Get your Google API key from https://aistudio.google.com/app/apikey
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
if not GOOGLE_API_KEY:
    raise ValueError("GOOGLE_API_KEY environment variable not set.")

# Initialize the Gemini client with the new SDK
client = genai.Client(api_key=GOOGLE_API_KEY)

# Store active chat sessions
# We will now store Gemini's chat session objects
sessions = {}

# Create FastAPI app
app = FastAPI()

def gemini_response(chat_session, user_prompt):
    """Get a response from the Gemini API."""
    response = chat_session.send_message(user_prompt)
    return response.text

@app.post("/twiml")
async def twiml_endpoint():
    """Endpoint that returns TwiML for Twilio to connect to the WebSocket"""
    # Note: Twilio ConversationRelay has built-in TTS. We specify a provider and voice.
    # You can change 'ElevenLabs' to 'Amazon' or 'Google' if you prefer their TTS.
    xml_response = f"""<?xml version="1.0" encoding="UTF-8"?>
    <Response>
    <Connect>
    <ConversationRelay url="{WS_URL}" welcomeGreeting="{WELCOME_GREETING}" ttsProvider="ElevenLabs" voice="FGY2WhTYpPnrIDTdsKH5" />
    </Connect>
    </Response>"""
    
    return Response(content=xml_response, media_type="text/xml")

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket endpoint for real-time communication"""
    await websocket.accept()
    call_sid = None
    
    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)
            
            if message["type"] == "setup":
                call_sid = message["callSid"]
                print(f"Setup for call: {call_sid}")
                # Start a new chat session for this call using the new SDK
                sessions[call_sid] = client.chats.create(
                    model="gemini-2.5-flash",
                    config={"system_instruction": SYSTEM_PROMPT}
                )
                
            elif message["type"] == "prompt":
                if not call_sid or call_sid not in sessions:
                    print(f"Error: Received prompt for unknown call_sid {call_sid}")
                    continue

                user_prompt = message["voicePrompt"]
                print(f"Processing prompt: {user_prompt}")
                
                chat_session = sessions[call_sid]
                response_text = gemini_response(chat_session, user_prompt)
                
                # The chat_session object automatically maintains history.
                
                # Send the complete response back to Twilio.
                # Twilio's ConversationRelay will handle the text-to-speech conversion.
                await websocket.send_text(
                    json.dumps({
                        "type": "text",
                        "token": response_text,
                        "last": True  # Indicate this is the full and final message
                    })
                )
                print(f"Sent response: {response_text}")
                
            elif message["type"] == "interrupt":
                print(f"Handling interruption for call {call_sid}.")
                
            else:
                print(f"Unknown message type received: {message['type']}")
                
    except WebSocketDisconnect:
        print(f"WebSocket connection closed for call {call_sid}")
        if call_sid in sessions:
            sessions.pop(call_sid)
            print(f"Cleared session for call {call_sid}")

if __name__ == "__main__":
    print(f"Starting server on port {PORT}")
    print(f"WebSocket URL for Twilio: {WS_URL}")
    uvicorn.run(app, host="0.0.0.0", port=PORT)