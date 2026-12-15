# DIDWW Inbound Calling

A voice bot that answers calls to your DIDWW number. DIDWW sends each call
through a Voice IN SIP trunk to `sip:{DID}@<your public IP>:5060`. The bot
listens there without registering anywhere (trunk mode) and answers.

The bot is one long-running process. It holds `CALL_SLOTS` calls at once
(default 2), each with its own pipeline, and starts a fresh conversation for
every call. A call beyond that is refused with `486 Busy Here`, and DIDWW
moves on to the trunk's failover, if you set one.

## Prerequisites

- A DIDWW number with channel capacity: a bundled SKU, dedicated channels,
  a capacity group, or metered (pay-per-minute) channels. A number without
  capacity cannot carry calls.
- A host with a public IP address. DIDWW must reach UDP port 5060 (SIP) and
  the bot's RTP ports. Allow only DIDWW's signalling and media addresses
  through your firewall: in trunk mode the bot answers any INVITE that
  reaches it, and every answered call spends API credits.
- API keys for Deepgram, OpenAI and Cartesia.

## Configure DIDWW

1. **Create a Voice IN trunk.** In the DIDWW panel, add a SIP trunk under
   Voice IN with:

   | Field | Value |
   |---|---|
   | Username | `{DID}` (DIDWW fills in the number that was called) |
   | Host | your public IP address |
   | Port | `5060` |
   | Transport protocol | UDP |
   | Media encryption | Disable |
   | Codecs | PCMU and PCMA first |
   | Authentication | off |

   The trunk's destination then reads `sip:{DID}@<your IP>:5060`.

2. **Route the number.** Assign your number to the trunk.

## Run the bot

```bash
cp env.example .env   # fill in the keys, DIDWW_NUMBER and PUBLIC_IP
uv sync
uv run bot.py
```

Port 5060 is privileged on some systems; run with the needed permission, or
set another port in both the trunk and `SIP_PORT`.

When the bot is ready, each slot logs a line like:

```
[slot 1] listening for sip:442071234567@203.0.113.10:5060
```

Call your number. The log shows `[slot 1] call from ...`, the bot introduces
itself, and you can talk to it. When either side hangs up, the slot logs
`call ended; waiting for the next one`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `DIDWW_NUMBER` | (required) | the number to answer, E.164 without `+` |
| `PUBLIC_IP` | `127.0.0.1` | this host's public IP: the trunk's host, and the address the bot binds and advertises in SDP. Set it for real calls; the default is loopback only |
| `SIP_PORT` | `5060` | the trunk's port |
| `CALL_SLOTS` | `2` | calls held at once |

## Troubleshooting

- **The phone rings but the bot logs nothing.** DIDWW's INVITE is not
  reaching the bot. Check the trunk's host and port, the number's assignment
  to the trunk, and your firewall.
- **The call connects but is silent.** RTP is blocked or misaddressed. The
  bot advertises `PUBLIC_IP` in its SDP, so it must be this host's public
  address, and DIDWW's media must be allowed in.
- **The call ends after about 30 seconds.** One side stopped receiving
  media: DIDWW's trunk and the bot each close a call after 30 seconds
  without RTP or RTCP. This is usually the same firewall or address problem.
