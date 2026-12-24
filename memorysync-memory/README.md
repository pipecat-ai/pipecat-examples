# MemorySync Memory: A Voice Agent That Remembers Callers

A Pipecat voice agent that remembers the people who call it. Tell it your name and that you're allergic to peanuts, hang up, and call again: it welcomes you back by name and still knows about the peanuts.

Memory comes from [MemorySync](https://memorysync.io) through [`pipecat-memorysync`](https://github.com/memorysyncio/memorysync-pipecat), a single frame processor that goes into the pipeline just before the LLM. The rest of the bot is a standard Deepgram, OpenAI and Cartesia pipeline.

## What Memory Across Calls Does

During a call, the LLM context holds the conversation. When the call ends, the context is gone, and the next call starts from nothing. Long-term memory keeps what matters about the caller between calls: their name, preferences, plans and the details they mentioned.

With `MemorySyncMemoryService` in the pipeline, two things happen on every caller turn:

- **Recall.** The service searches the caller's memories for what is relevant to what they just said and adds the results to the context, before the LLM replies. A turn waits at most 1.2 seconds for memories. If they are late, the reply goes ahead without them, so a slow network never leaves the caller in silence.
- **Capture.** The service sends what the caller said to MemorySync in the background. MemorySync extracts the lasting facts ("is allergic to peanuts", "is planning a trip to Lisbon in March") and stores those, not the transcript. The bot's own replies are never stored, and filler such as "okay" or "thanks" stores nothing.

The bot adds one thing of its own: when a call starts, it looks the caller up and greets a returning caller by name.

## Prerequisites

- Python 3.11 or later and [uv](https://docs.astral.sh/uv/)
- API keys for [Deepgram](https://console.deepgram.com/), [OpenAI](https://platform.openai.com/api-keys) and [Cartesia](https://play.cartesia.ai/)
- A MemorySync API key: [create an account](https://app.memorysync.io/register) (there is a free plan), select a project in the header, and create a key on the **My API Keys** page with **Read** and **Write** selected

## Setup

1. Copy the environment file and add your keys:

   ```bash
   cp env.example .env
   ```

   | Variable                    | Description                                                                                        |
   | --------------------------- | -------------------------------------------------------------------------------------------------- |
   | `DEEPGRAM_API_KEY`          | Speech-to-text.                                                                                    |
   | `OPENAI_API_KEY`            | The LLM.                                                                                           |
   | `CARTESIA_API_KEY`          | Text-to-speech.                                                                                    |
   | `MEMORYSYNC_API_KEY`        | Long-term memory.                                                                                  |
   | `MEMORYSYNC_USER_ID`        | Who is calling, for browser calls. Defaults to `demo-caller`. Phone calls use the caller's number. |
   | `MEMORYSYNC_RECALL_TIMEOUT` | Seconds a turn waits for memories. Defaults to `1.2`.                                              |

2. Install the dependencies:

   ```bash
   uv sync
   ```

3. Run the bot:

   ```bash
   uv run bot.py
   ```

## Try It: Two Calls

1. Open [http://localhost:7860/client](http://localhost:7860/client) and connect. The bot doesn't know you yet, so it asks for your name.
2. Tell it something about yourself: "I'm Alex. I'm allergic to peanuts, and I'm planning a trip to Lisbon in March."
3. Disconnect and wait about 10 seconds. MemorySync extracts the facts in the background, so they take a few seconds to become searchable.
4. Reload the page and connect again. The bot welcomes Alex back. Ask "Can you suggest a snack for the flight?" and the answer leaves out the peanuts.

The extracted facts appear in **Memory Explorer** on the [MemorySync dashboard](https://app.memorysync.io), under the user `demo-caller`. To start over as someone new, set a different `MEMORYSYNC_USER_ID` and restart the bot.

If replies come back without memories on a slow connection, raise `MEMORYSYNC_RECALL_TIMEOUT` (to `6.0`, for example) while you develop.

## How the Code Works

All of it is in [`bot.py`](bot.py).

### Identify the Caller

Memories belong to a user id. The same person must get the same id on every call, or each call starts from nothing:

```python
def caller_id(runner_args: RunnerArguments) -> str:
    call_data = runner_args.call_data
    if call_data and call_data.from_number:
        return f"phone:{call_data.from_number}"
    return os.getenv("MEMORYSYNC_USER_ID", "demo-caller")
```

Phone transports report the caller's number in `runner_args.call_data`, which is a natural id for a phone line. A browser call carries no identity, so the id comes from `MEMORYSYNC_USER_ID`. In your own app, use the id your system already has for the user, such as an account id. A random id per session means nothing is ever recalled.

### Add the Memory Service to the Pipeline

`MemorySyncMemoryService` goes between the user context aggregator and the LLM:

```python
memory = MemorySyncMemoryService(
    api_key=os.getenv("MEMORYSYNC_API_KEY"),
    user_id=user_id,
    params=MemorySyncMemoryService.InputParams(
        recall_timeout=float(os.getenv("MEMORYSYNC_RECALL_TIMEOUT", "1.2")),
    ),
)

pipeline = Pipeline(
    [
        transport.input(),
        stt,
        user_aggregator,
        memory,
        llm,
        tts,
        transport.output(),
        assistant_aggregator,
    ]
)
```

There, it sees every `LLMContextFrame` on its way to the LLM. For each one it:

1. Takes the caller's latest message as the search query and asks MemorySync for the relevant memories, waiting at most `recall_timeout` seconds. Messages shorter than 8 characters, such as "yes", skip recall.
2. Adds what it finds to the context as one `system` message. The block from the previous turn is removed first, so blocks don't pile up turn after turn, and a block is never sent back as something the caller said.
3. Sends the caller's new message to MemorySync right away, before the LLM replies, so the facts in it are on their way even if the caller hangs up mid-answer. A voice aggregator closes a message at every pause, so the pieces of one utterance are sent together. The bot's previous question goes along as context, which lets "the aisle one, please" be understood. It is never stored.
4. Pushes the frame on to the LLM, with or without memories.

A timeout, a network error or a plan limit means no memories for that turn and nothing else. A key that MemorySync rejects is logged once as a warning that starts with `memorysync:`.

### Greet a Returning Caller

The service's own recall runs on caller turns, and when the call starts there hasn't been one yet. So the bot asks for the caller's profile itself and turns it into the instruction for the first reply:

```python
@transport.event_handler("on_client_connected")
async def on_client_connected(transport, client):
    try:
        known = await asyncio.wait_for(
            memory.get_context_block(), timeout=GREETING_RECALL_TIMEOUT
        )
    except asyncio.TimeoutError:
        known = ""
    if known:
        greeting = (
            f"{known}\n\nThis caller has called before. Welcome them back, by name if "
            "you know it, and mention one thing you remember about them."
        )
    else:
        greeting = "This is a new caller. Say hello and ask for their name."
    context.add_message({"role": "developer", "content": greeting})
    await worker.queue_frames([LLMRunFrame()])
```

`get_context_block()` returns the caller's memories as a block ready for the prompt, or an empty string when there are none or MemorySync can't be reached. `recall_timeout` doesn't apply to it, so the bot gives it 2 seconds of its own. The message stays in the context, so the LLM keeps those facts for the rest of the call.

### End the Call

The memory service sends each turn as soon as it sees it, so when the caller hangs up there is usually nothing left to send. After the pipeline stops, `aclose()` gives any send still in flight up to 3 seconds to finish and closes the HTTP client:

```python
await runner.run()
await memory.aclose()
```

## Phone Calls

On a telephony transport that reports the caller's number, that number becomes the caller's user id:

- **Twilio** passes the caller's number only when the TwiML asks for it. Follow the [twilio-chatbot](../twilio-chatbot/inbound/) setup, and add a `from_number` parameter to the stream in your TwiML Bin:

  ```xml
  <?xml version="1.0" encoding="UTF-8"?>
  <Response>
    <Connect>
      <Stream url="wss://your-url.ngrok.io/ws">
        <Parameter name="from_number" value="{{From}}" />
      </Stream>
    </Connect>
  </Response>
  ```

  Then run `uv run bot.py --transport twilio`.

- **Telnyx** and **Exotel** send the caller's number on their own.

When no number arrives, every call uses `MEMORYSYNC_USER_ID`, so all callers share one memory. That works for a demo, and not for anything with more than one caller.

## Learn More

- [MemorySync memory service reference](https://docs.pipecat.ai/api-reference/server/services/memory/memorysync) on docs.pipecat.ai: every parameter of `MemorySyncMemoryService`
- [`pipecat-memorysync`](https://github.com/memorysyncio/memorysync-pipecat): source, changelog and issues
- [MemorySync guide for Pipecat](https://docs.memorysync.io/guides/pipecat): billing and troubleshooting
