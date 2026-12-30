# LangWatch Tracing for Pipecat

This demo sends Pipecat traces to [LangWatch](https://langwatch.ai) over OpenTelemetry. LangWatch is an open-source platform to trace, evaluate and test LLM apps and agents. You can use LangWatch Cloud or [self-host it](https://langwatch.ai/docs/self-hosting/overview).

## Setup Instructions

### 1. Get Your LangWatch API Key

Sign up at [app.langwatch.ai](https://app.langwatch.ai), create a project, and copy its API key from the project settings.

### 2. Environment Configuration

Copy `env.example` to `.env` and fill in your keys:

```
ENABLE_TRACING=true
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=https://app.langwatch.ai/api/otel/v1/traces
OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer%20your_langwatch_api_key
# Set to any value to enable console output for debugging
# OTEL_CONSOLE_EXPORT=true

# Service API keys
DEEPGRAM_API_KEY=your_key_here
CARTESIA_API_KEY=your_key_here
OPENAI_API_KEY=your_key_here
```

For a self-hosted LangWatch, change the endpoint:

```
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=https://<YOUR-LANGWATCH-INSTANCE>/api/otel/v1/traces
```

> The `%20` is the space between `Bearer` and your key. The OpenTelemetry SDK decodes header values it reads from the environment.

### 3. Install Dependencies

```bash
uv sync
```

> Use the HTTP exporter (`opentelemetry-exporter-otlp-proto-http`), not the gRPC exporter. LangWatch accepts OTLP over HTTP only.

### 4. Run the Demo

```bash
uv run bot.py
```

Open [http://localhost:7860](http://localhost:7860) and talk to the bot. Ask about the weather to trigger a function call.

### 5. View Traces in LangWatch

Open your project in [LangWatch](https://app.langwatch.ai). Each call is one trace: a `conversation` span, a `turn` span for each turn, and the `stt`, `llm` and `tts` spans under each turn. The `llm` spans carry the model, the messages and the token counts.

## LangWatch-Specific Configuration

The HTTP exporter reads the endpoint and the API key from the environment:

```python
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

otlp_exporter = OTLPSpanExporter()

setup_tracing(
    service_name="pipecat-demo",
    exporter=otlp_exporter,
    console_export=bool(os.getenv("OTEL_CONSOLE_EXPORT")),
)
```

The worker adds three attributes that LangWatch reads: `langwatch.thread.id` groups traces into a conversation, `langwatch.user.id` names the user, and `langwatch.labels` adds labels to filter on:

```python
worker = PipelineWorker(
    pipeline,
    enable_tracing=IS_TRACING_ENABLED,
    conversation_id=conversation_id,
    additional_span_attributes={
        "langwatch.thread.id": conversation_id,
        "langwatch.user.id": "demo-user",
        "langwatch.labels": ["pipecat", "voice"],
    },
)
```

In your own bot, pass your call ID and your user's ID instead.

## Troubleshooting

- **No traces in LangWatch**: Check that `ENABLE_TRACING` is set, that the endpoint ends in `/api/otel/v1/traces`, and that the API key belongs to the project you are looking at.
- **401 from the exporter**: Check that the header value starts with `Bearer%20`.
- **Last turn missing**: Spans are exported in batches. The bot flushes the tracer provider when the client disconnects; do the same in your own bot before it exits.

## References

- [LangWatch OpenTelemetry guide](https://langwatch.ai/docs/integration/opentelemetry/guide)
- [Pipecat OpenTelemetry tracing](https://docs.pipecat.ai/api-reference/server/utilities/opentelemetry)
