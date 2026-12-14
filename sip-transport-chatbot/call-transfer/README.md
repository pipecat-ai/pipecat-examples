# SIP bot that transfers a caller to an agent and carries the call itself

A voice bot answers a phone call and helps the caller. When the caller needs
a person, the bot:

1. tells the caller it is connecting them,
2. **calls the agent**, while the caller hears a ring tone,
3. **connects** the caller to the agent when the agent answers, and takes no
   further part in the call, or, if the agent cannot be reached, **returns to
   the caller**.

```
caller ─── call ─── bot                         steps 1 and 2: the bot talks to the caller
caller ─── call ─── bot ─── call ─── agent      step 3: connected through the bot, which is silent
```

The bot never asks the far end to do anything: no SIP REFER is sent. The SIP
transport holds both calls and carries the audio between them. That is why
this transfer works where the far end is a carrier's SIP trunk, which refuses
a REFER.

The price is that **the call runs through the bot's process until it ends.**
Two examples sit beside this one:

- [call-transfer-briefing](../call-transfer-briefing) is the same transfer with
  one more step: the bot tells the agent who is calling and why before it
  connects them.
- [attended-transfer](../attended-transfer) shows the other way: the far end
  connects the two people itself and the bot's process is free at once, but
  the far end must support REFER with Replaces.

## How it works

| Step | Transport | In this bot |
|---|---|---|
| Transfer the caller | `SIPCallTransferFrame` | the LLM's `transfer_to_agent` tool queues a sentence, then the frame |
| The agent is being called | `on_call_transfer_initiated` event | logged |
| The agent answered | `on_call_transfer_answered` event | logged |
| The bot is out of the call | `on_client_disconnected` event | the bot ends its pipeline |
| The agent was not reached | `on_call_transfer_completed` event, `failed` | the bot tells the caller |
| The call is over | `on_call_transfer_completed` event, `completed` | logged, with who hung up |

Four details in `bot.py` are worth reading:

- **The transfer follows a sentence.** "I'm connecting you to an agent now"
  must be spoken before the bot goes silent. The tool queues the sentence and
  then a `SIPCallTransferFrame`; the transport starts the transfer when the
  sentence has been sent. Both are marked `interruptible = False`, so a caller
  who talks over the sentence does not cancel the transfer. To transfer at
  once, call `transport.sip_call_transfer(settings)` instead.
- **The bot ends its pipeline when the two are connected.** At that moment the
  transport reports the bot's own call as ended, with the same
  `on_client_disconnected` a hang-up gives, and the bot does what it always
  does there: it stops. The speech and language services close; the call goes
  on.
- **`returnOnFailure`.** With it, an agent who does not answer, is busy or
  declines leaves the bot back in the call with the caller, and the bot says
  so. Without it the caller's call ends, which is what Daily's
  `sip_call_transfer` does.
- **What the agent sees.** `callerName` sets the name shown on the agent's
  phone. The bot's one-sentence summary travels as an `X-Summary` header.

While the agent's phone rings the caller hears a ring tone. For music, give
`SIPParams` a `hold_mixer`, as the attended-transfer example does.

## The process must outlive the pipeline

The connected call lives in the bot's process. The runner used here
(`uv run bot.py -t sip -d`) knows that: after the bot's pipeline has ended it
keeps the process up until the call is over, and then exits.

A bot with a `main` of its own needs one line for the same effect:

```python
from pipecat.transports.sip.transport import wait_for_call_transfers

await runner.run()
await wait_for_call_transfers()
```

Without it the process exits when the pipeline ends, and the caller and the
agent are hung up at that moment. While it waits, Ctrl-C or a `SIGTERM` also
hangs both up before the process exits.

## Requirements

- Docker, for the bundled FreeSWITCH
- Two softphones on this computer: one for the caller, one for the agent
  (for example [Linphone](https://www.linphone.org/) and
  [Zoiper](https://www.zoiper.com/))
- API keys for Deepgram, OpenAI and Cartesia

`pipecat-ai[sip]` installs the bot's SIP stack,
[baresip-python](https://daily-co.github.io/baresip-python/), as a binary
wheel, so the bot itself needs no other SIP software.

## Run it

Every command runs from this directory.

**1. Start FreeSWITCH.**

```bash
docker compose -f freeswitch/docker-compose.yml up -d
```

It is the same FreeSWITCH as the other two transfer examples'. If one of
theirs is running, skip this step.

It has three accounts, all with the password `example1234`:

| Account | Used by |
|---|---|
| `1001` | the bot |
| `1002` | the caller's softphone |
| `1003` | the agent's softphone |

**2. Register the two softphones.** In each, add an account with server
`127.0.0.1:5080`, transport UDP, the username from the table and the password
above.

With both softphones on one computer, use headphones for at least one of them,
or each picks up the other's sound once they are connected.

**3. Start the bot.**

```bash
uv sync
cp env.example .env     # then fill in the three API keys
uv run bot.py -t sip -d
```

Wait for `Registered as sip:1001@127.0.0.1:5080; waiting for a call`.

The bot serves one call and then exits. Start it again for the next call, and
wait for that line before dialling.

**4. Call it.** From the caller's softphone dial `1001`. Talk to the bot, then
ask to speak to a person.

- The bot says it is connecting you, and you hear a ring tone.
- The agent's softphone rings. Answer it: the ring tone stops and the two
  softphones are connected.
- Hang up on either softphone. The other call ends, and the bot's process
  exits.

Try the other endings too: reject the call on the agent's softphone, or let it
ring out. The bot comes back and tells the caller the agent could not be
reached.

## Softphones on other devices

FreeSWITCH is reachable from this computer only by default. To use phones on
your network, change the password in `freeswitch/freeswitch.xml`, then start
it with this computer's address on that network:

```bash
EXTERNAL_IP=192.168.1.20 BIND_IP=0.0.0.0 docker compose -f freeswitch/docker-compose.yml up -d
```

Use the same address in place of `127.0.0.1` in `.env` (`SIP_DOMAIN` and
`AGENT_SIP_URI`) and in the softphones, and remove `SIP_NET_INTERFACE` from
`.env`.

## Using your own PBX or SIP trunk

Point `SIP_USER`, `SIP_PASS`, `SIP_DOMAIN` and `AGENT_SIP_URI` at it. Nothing
is asked of the far end beyond placing and receiving calls.

- **A phone number as the agent.** With `SIPParams(trunk="sip.example.com")`,
  `toEndPoint` may be a number that starts with `+`; the bot calls
  `sip:+15551234567@sip.example.com`.
- **Who the agent sees.** The call to the agent comes from the bot's own
  account, because a trunk refuses a call from an address it does not know.
  To show the agent who the caller is, send it in `sipHeaders` in the form
  your system reads, such as `P-Asserted-Identity` or `Diversion`.

## Limits

- **The bot's process carries the call.** It must stay up, and reachable by
  both parties, until the call ends. A deploy or a restart of the process ends
  the call.
- **Two hours.** A connected call is ended after
  `SIPParams.call_transfer_max_secs`, 7200 by default. The application can end
  one earlier with `transport.sip_end_call_transfer()`.
- **The agent has 30 seconds to answer.** After that the transfer fails and the
  bot is back with the caller.
- **Audio only.** Keypad digits are passed between the two calls; video is not.
- **The bot cannot come back** once the two are connected, and it never speaks
  to the agent. For a bot that tells the agent who is calling before it
  connects them, see the [call-transfer-briefing example](../call-transfer-briefing).
- **The summary header.** Whether an agent's phone or desktop shows `X-Summary`
  depends on the PBX in between.
- **One transfer at a time**, and one call per bot process.

## Stop

```bash
docker compose -f freeswitch/docker-compose.yml down
```
