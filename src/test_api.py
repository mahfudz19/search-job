import os
from dotenv import load_dotenv
from anthropic import Anthropic

from utils import responseAiToText

load_dotenv()

api_key = os.getenv("AI_API_KEY")
base_url = os.getenv("AI_BASE_URL")
assert api_key and base_url, "Isi AI_API_KEY dan AI_BASE_URL di .env"

client = Anthropic(api_key=api_key, base_url=base_url)

response = client.messages.create(
    # model="ag/gemini-4-hydrogen-low",
    model="cc/claude-haiku-5-5",
    max_tokens=100,
    messages=[
        {
            "role": "user",
            "content": "Halo Claude, balas singkat saja."
        }
    ]
)

responseAiToText.print_ai_response(response)