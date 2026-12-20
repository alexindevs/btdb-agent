from typing import Literal

from pydantic import BaseModel

from app.llm import complete


class Greeting(BaseModel):
    message: str
    mood: Literal["happy", "neutral", "grumpy"]


if __name__ == "__main__":
    result = complete(
        [{"role": "user", "content": "Greet someone arriving at a Lagos networking event."}],
        Greeting,
    )
    print(result)
    print(type(result).__name__, "|", result.mood)
