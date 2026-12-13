# Agnost AI Tracing for Pipecat

This demo sends Pipecat traces to [Agnost AI](https://agnost.ai) over OpenTelemetry. Agnost AI groups the spans into users and conversations, so you can review each call turn by turn and see where the agent fails in production: failed tool calls, frustrated users, and slow responses.

## Setup Instructions

### 1. Create an Agnost AI Project

Sign up at [app.agnost.ai](https://app.agnost.ai), create a project, and copy its project ID.

### 2. Environment Configuration

Copy `env.example` to `.env` and fill in your keys:

```
ENABLE_TRACING=true
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=https://otel.agnost.ai/v1/traces
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
OTEL_EXPORTER_OTLP_HEADERS=X-Agnost-Project-ID=your-project-id
# Set to any value to enable console output for debugging
# OTEL_CONSOLE_EXPORT=true

# Service API keys
DEEPGRAM_API_KEY=your_key_here
CARTESIA_API_KEY=your_key_here
OPENAI_API_KEY=your_key_here
```

### 3. Set up a venv and install Dependencies

```bash
uv sync
```

> Install only the http exporter. If you have a conflict, uninstall the grpc exporter.

### 4. Run the Demo

```bash
uv run bot.py
```

Open [http://localhost:7860](http://localhost:7860) and talk to the bot. Ask about the weather to trigger a function call.

### 5. View Traces in Agnost AI

Open **Users** in [Agnost AI](https://app.agnost.ai). The conversation shows up under `demo-user` with its user and assistant turns, each LLM call's model, token counts, time to first byte, and latency, and the `get_current_weather` call with its arguments and result.

## Evals

`evals/` drives this bot through a weather conversation automatically, with no browser and no microphone. The eval harness connects to the bot over a local WebSocket, sends the user's turns as text, and asserts on what comes back: the `weather` scenario asks about the weather, checks that the bot calls `get_current_weather` and answers with its result, then asks a follow-up about the same answer. The checks are plain text matches, so the scenario needs only `OPENAI_API_KEY` (no judge model). With tracing enabled, each run also shows up in Agnost AI as a conversation.

The harness ships in the `evals` extra, which `uv sync` installs from this project's dev dependencies (the deployed image builds with `--no-dev` and skips it). Run the suite, which starts a fresh bot per scenario:

```bash
uv run pipecat eval suite evals/manifest.yaml
```

Results land in `evals/test-runs/<timestamp>/`, and the suite exits non-zero if anything fails. To iterate on the scenario against a bot you're already running:

```bash
uv run bot.py                                          # terminal 1
uv run pipecat eval run evals/scenarios/weather.yaml -v # terminal 2
```

## Agnost AI-Specific Configuration

The HTTP exporter reads the endpoint and the project ID header from the environment:

```python
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

otlp_exporter = OTLPSpanExporter()

setup_tracing(
    service_name="pipecat-demo",
    exporter=otlp_exporter,
    console_export=bool(os.getenv("OTEL_CONSOLE_EXPORT")),
)
```

The worker passes a conversation ID and user attributes. Agnost AI uses `conversation_id` as the conversation ID, `enduser.id` to group conversations by user, and `user.*` and `conversation.*` attributes as metadata you can filter on:

```python
worker = PipelineWorker(
    pipeline,
    params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
    enable_tracing=IS_TRACING_ENABLED,
    conversation_id=str(uuid.uuid4()),
    additional_span_attributes={
        "enduser.id": "demo-user",
        "user.plan": "free",
        "conversation.channel": "web",
    },
)
```

In your own bot, pass your call ID and your customer's ID instead.

## Troubleshooting

- **No traces in Agnost AI**: Check that `X-Agnost-Project-ID` is set in `OTEL_EXPORTER_OTLP_HEADERS` and that the endpoint ends in `/v1/traces`.
- **Missing function calls**: Agnost AI reads function calls and their results from the OpenAI chat format context, so use an OpenAI-compatible chat completions LLM service.
- **Last turn missing**: Spans are exported in batches. The bot flushes the tracer provider when the client disconnects; do the same in your own bot before it exits.

## References

- [Agnost AI Pipecat guide](https://docs.agnost.ai/pipecat)
- [Pipecat OpenTelemetry tracing](https://docs.pipecat.ai/api-reference/server/utilities/opentelemetry)
