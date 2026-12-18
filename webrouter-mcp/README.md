# Web search with the WebRouter MCP server

A voice bot that looks things up on the web while you talk to it. It connects
to the [WebRouter](https://github.com/Nimbleway/webrouter) MCP server over
stdio with `MCPClient` and gives the LLM two tools:

- `search`: finds pages for a query.
- `extract`: reads a page and returns its text.

Both run without an API key. If a backend fails, WebRouter tries the next one
available, which can add some latency to that call.

Try asking _"What's new in the latest Python release? Check the official
site."_ The bot searches, reads the page and tells you which site the answer
came from.

## How it works

`bot.py` starts the server with the `web-router-mcp` command that `uv sync`
installs, and passes its tools to the LLM:

```python
mcp = MCPClient(server_params=webrouter_server_params(), tools_filter=["search", "extract"])

context = LLMContext(messages=[...], tools=await mcp.tools())
```

`webrouter_server_params()` sets a few environment variables for the server:

| Variable                        | Value            | Why                                                       |
| ------------------------------- | ---------------- | --------------------------------------------------------- |
| `WEB_ROUTER_MCP_TOOLS`          | `search,extract` | The server lists only the tools this bot uses.            |
| `WEB_ROUTER_MCP_CWD_ENV`        | `off`            | The server doesn't read the `.env` in this folder.        |
| `WEB_ROUTER_MCP_REMEMBERED_ENV` | `off`            | The server doesn't read a `.env` it was told to remember. |
| `WEB_ROUTER_MCP_MAX_CHARS`      | `8000`           | Caps how much page text goes back to the LLM.             |

The MCP SDK hands the server only a few safe variables (`PATH`, `HOME`, ...)
plus these, so the Deepgram, OpenAI and Cartesia keys in your `.env` stay with
the bot, and the server runs keyless. To give WebRouter more backends, add
their keys to that `env` dict; the
[WebRouter documentation](https://docs.webrouter.net/) lists them.

## Quick start

```bash
uv sync
cp env.example .env   # add your API keys
uv run bot.py
```

Open http://localhost:7860/client in your browser and click **Connect**.

To use Daily instead, run `uv run bot.py -t daily` with `DAILY_API_KEY` set.

## Requirements

- Python 3.11+
- Deepgram, OpenAI and Cartesia API keys
- No key for web search and page reading
