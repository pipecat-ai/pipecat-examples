# DIDWW Voice Bot Examples

Voice bots on [DIDWW](https://www.didww.com/) phone numbers. DIDWW is a SIP
carrier: it delivers calls to your numbers over SIP and places your outbound
calls over SIP. There is no media-streaming API, so these bots use Pipecat's
SIP transport (`pipecat-ai[sip]`) and exchange RTP audio with DIDWW directly.
No webhook server is involved.

## Examples

### 🔽 [Inbound calling](./inbound/)

A caller dials your DIDWW number; DIDWW sends the call to the bot through a
Voice IN SIP trunk. The bot stays up and answers several calls at once.

### 🔼 [Outbound calling](./outbound/)

The bot calls a phone number through a DIDWW Voice OUT trunk, presenting one
of your DIDWW numbers as the caller ID.

## Architecture

```
Phone ↔ PSTN ↔ DIDWW ──SIP (UDP 5060)──→ bot
                  ↕          RTP audio      ↕
                  └─────────────────────────┘
bot: Pipecat SIPTransport → Deepgram STT → OpenAI LLM → Cartesia TTS
```

Each call is one SIP dialog with RTP audio in G.711 (PCMU or PCMA) at 8 kHz.

## Requirements

- A DIDWW account with a number and channel capacity for it, or Voice OUT
  credentials for outbound
- A host with a **public IP address** that DIDWW can reach on UDP (SIP and
  RTP). The SIP stack runs in the bot process, so the bot itself must be
  reachable; it cannot run behind NAT without port forwarding, and it does
  not deploy to Pipecat Cloud.
- Python 3.11+ and [uv](https://docs.astral.sh/uv/)
- API keys for Deepgram, OpenAI and Cartesia

## Secure calls (TLS and SRTP)

These examples use plain UDP and RTP. For encrypted signalling and media, put
a registrar with a TLS certificate in front of the bot: point the DIDWW trunk
at it over TLS on port 5061 with SRTP (SDES), and have the bot register to
it. The bot accepts SRTP when DIDWW offers it.
[`sip-transport-chatbot/kamailio`](../sip-transport-chatbot/kamailio/) is a
self-hosted Kamailio registrar to start from.

## What to expect from DIDWW

- **Caller ID.** DIDWW can rewrite the caller number shown on an inbound call.
- **Media timeout.** A Voice IN trunk ends a call after 30 seconds without
  media by default (`RTP timeout` on the trunk). The bot does the same on its
  side: Pipecat's SIP transport closes a call that receives no RTP or RTCP
  for 30 seconds (`rtp_timeout`). A caller who just stays quiet keeps the
  call up; one whose phone or network dies is dropped about 30 seconds later.
- **Routing limits.** Some destinations refuse some caller IDs. A call from a
  US caller ID to a US number, for example, fails with
  `403 Destination number blacklisted by routing plan`.
