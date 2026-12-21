import json

from openai import BadRequestError, OpenAI
from pydantic import BaseModel, ValidationError

from app.config import settings

# One shared client. The SDK retries 429s and transient network errors itself,
# waiting per the Retry-After header. The timeout stops one stuck call from
# freezing a demo.
client = OpenAI(
    base_url=settings.llm_base_url,
    api_key=settings.llm_api_key.get_secret_value(),
    max_retries=3,
    timeout=30.0,
)


def complete[T: BaseModel](
    messages: list[dict], schema: type[T], temperature: float | None = None
) -> T:
    """Send messages to the model and return a validated `schema` instance.

    This function adds a system message with the JSON Schema (which also
    satisfies JSON mode's "the word JSON must appear" rule), so callers
    don't need to describe the output format.
    If the reply fails validation, it retries once, showing the model its
    bad reply and the error. A second failure raises ValidationError.
    """
    schema_message = {
        "role": "system",
        "content": (
            "Reply with a single JSON object that matches this JSON Schema, "
            "and nothing else:\n" + json.dumps(schema.model_json_schema())
        ),
    }
    convo = [schema_message, *messages]

    for attempt in range(2):
        try:
            response = client.chat.completions.create(
                model=settings.llm_model,
                messages=convo,
                response_format={"type": "json_object"},
                **({} if temperature is None else {"temperature": temperature}),
            )
        except BadRequestError as e:
            # The provider rejected the generation itself as invalid JSON, so
            # there is no reply to show the model. Any other 400 is our bug.
            if e.code != "json_validate_failed" or attempt == 1:
                raise
            convo = [
                *convo,
                {
                    "role": "user",
                    "content": "Your last reply was not valid JSON. "
                    "Return a single valid JSON object only.",
                },
            ]
            continue
        reply = response.choices[0].message.content or ""
        try:
            return schema.model_validate_json(reply)
        except ValidationError as e:
            if attempt == 1:
                raise
            convo = [
                *convo,
                {"role": "assistant", "content": reply},
                {
                    "role": "user",
                    "content": (
                        f"That reply failed validation:\n{e}\n"
                        "Return corrected JSON only."
                    ),
                },
            ]


def complete_text(messages: list[dict], temperature: float = 0.9) -> str:
    """Plain-prose reply, for writing emails. No JSON mode and no schema.

    A higher temperature gives more varied phrasing across emails.
    """
    response = client.chat.completions.create(
        model=settings.llm_model, messages=messages, temperature=temperature
    )
    text = (response.choices[0].message.content or "").strip()
    if not text:
        raise ValueError("The model returned an empty reply.")
    return text
