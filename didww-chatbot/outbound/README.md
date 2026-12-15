# DIDWW Outbound Calling

A voice bot that calls a phone number through a DIDWW Voice OUT trunk. It
sends the INVITE to DIDWW's outbound proxy, answers the digest challenge with
the trunk's credentials, and starts the conversation when the callee picks
up. It places one call and exits when the call ends.

## Prerequisites

- A DIDWW Voice OUT trunk with credentials (DIDWW panel > Voice OUT > your
  trunk > Credentials & IP). If the trunk also checks source IPs, add this
  host's public IP to its list.
- A number on your DIDWW account to present as the caller ID.
- A host with a public IP address that DIDWW can reach for RTP.
- API keys for Deepgram, OpenAI and Cartesia.

## Run the bot

```bash
cp env.example .env   # fill in the keys, trunk credentials, CALLER_ID and PUBLIC_IP
uv sync
uv run bot.py 447700900123
```

Numbers are in E.164 without `+`. The bot logs
`Calling 447700900123 via fra.eu.out.didww.com as <CALLER_ID>`, then
`Callee answered` when the call connects, and introduces itself.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `DIDWW_OUT_USER`, `DIDWW_OUT_PASS` | (required) | the Voice OUT trunk's credentials |
| `DIDWW_OUT_PROXY` | `fra.eu.out.didww.com` | the outbound proxy your trunk page names |
| `CALLER_ID` | (required) | the number to present, E.164 without `+` |
| `PUBLIC_IP` | `127.0.0.1` | this host's public IP, advertised in the call's SIP and SDP. Set it for real calls; the default is loopback only |
| `DIAL_NUMBER` | (none) | number to dial when none is given on the command line |

## Troubleshooting

- **`403 Destination number blacklisted by routing plan`.** DIDWW refuses
  that caller ID and destination pair. A US caller ID calling a US number
  gets this, for example; present a number from another country.
- **`401` or `407` and no call.** The trunk's credentials are wrong, or the
  trunk does not accept this host's IP.
- **The callee answers but hears nothing.** RTP is blocked or `PUBLIC_IP` is
  not this host's public address.
