# SIP bot that hands a caller to an agent, after briefing the agent

A voice bot answers a phone call and helps the caller. When the caller needs
a person, the bot:

1. calls the agent **while it keeps talking to the caller**,
2. puts the caller on **hold music** once the agent answers,
3. **tells the agent** who is calling and why, and asks whether they can take
   the call,
4. **connects** the caller to the agent and leaves, or, if the agent cannot
   take the call, **returns to the caller**.

```
caller ─── call ───┐
                   bot ─── call ─── agent      steps 1 to 3: the bot holds both calls
caller ─────────── call ─────────── agent      step 4: connected, the bot is gone
```

This is an attended transfer with a briefing. The plain attended transfer,
`sip_attended_transfer`, connects the caller the moment the agent answers; the
bot never speaks to the agent.

## How it works

The SIP transport holds two calls during the transfer, and the pipeline (what
the bot hears and says) is on one of them at a time.

| Step | Transport call | In this bot |
|---|---|---|
| Call the agent | `sip_start_attended_transfer` | the LLM's `transfer_to_agent` tool |
| The agent answered | `on_attended_transfer_answered` event | the bot says "please hold" to the caller |
| Turn to the agent | `sip_brief_attended_transfer` | taken by the bot when that sentence has played |
| Connect and leave | `sip_complete_attended_transfer` | the LLM's `connect_caller_to_agent` tool |
| Back to the caller | `sip_cancel_attended_transfer` | the LLM's `return_to_caller` tool |
| No answer, or the agent hung up | `on_attended_transfer_failed` event | the bot tells the caller |

Four details in `bot.py` are worth reading:

- **Hold music** is a `SoundfileMixer` passed as `SIPParams(hold_mixer=...)`.
  The caller hears it exactly while the pipeline is on the agent's call. The
  file must be mono and at the transport's output sample rate (8 kHz here).
- **A step that follows a sentence is a frame, not a method call.** "Please
  hold while I explain" must finish before the pipeline leaves the caller. The
  bot queues a `TransferStepFrame` behind the sentence; a small processor after
  the transport's output takes the step when the frame arrives.
- **The LLM is told who can hear it.** Each time the pipeline changes call, the
  bot adds a note to the conversation ("You are now speaking with the AGENT").
- **The bot stops listening while it changes call.** See the next section.

## Why the bot stops listening around a move

The caller and the agent share the bot's one LLM context, and a transcript
arrives a second or two after the words were spoken. The transport switches
the audio at once; the words already on their way do not switch with it.

Without care, this happens:

1. The bot says "Please hold while I explain", and the caller answers "okay,
   thanks" while it is still speaking.
2. The bot moves to the agent and adds its note, "You are now speaking with
   the AGENT".
3. The transcript of "okay, thanks" arrives now. It is recorded after the
   note, so the LLM takes it for the agent's first words and replies to it.
   The agent hears the bot introduce itself twice.

So the bot ignores what it hears from just before each sentence that
announces a move until it is with the person it talks to next:

| The bot stops listening | It listens again |
|---|---|
| when the agent answers, before "Please hold while I explain" | once it is with the agent |
| before "I'm connecting you now" | only if connecting fails, back with the caller |
| | whenever it returns to the caller: the agent declines, hangs up, or never answers |

In `bot.py` this is `TransferMute`, a user mute strategy given to the user
aggregator, and the two helpers `stop_listening()` and `listen_again()`. While
muted, the aggregator drops the audio, the transcripts and the interruptions,
and the helpers also drop a turn the speaker had not finished.

The cost: what the caller says during "Please hold while I explain" is lost.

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

It has three accounts, all with the password `example1234`:

| Account | Used by |
|---|---|
| `1001` | the bot |
| `1002` | the caller's softphone |
| `1003` | the agent's softphone |

**2. Register the two softphones.** In each, add an account with server
`127.0.0.1:5080`, transport UDP, the username from the table and the password
above.

With both softphones on one computer, use headphones for at least one of them.
Otherwise the hold music from the caller's softphone reaches the agent's
microphone, and the bot hears music where it expects the agent.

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

- The agent's softphone rings while the bot keeps talking to you.
- Answer on the agent's softphone. The caller hears "please hold", then music.
- On the agent's softphone the bot explains the call. Say you will take it:
  the two softphones are connected and the bot's session ends. Say you cannot:
  the music stops and the bot is back with the caller.

Try the other endings too: let the agent's softphone ring out, or reject the
call there. The bot tells the caller the agent could not be reached.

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

## Using your own PBX

Point `SIP_USER`, `SIP_PASS`, `SIP_DOMAIN` and `AGENT_SIP_URI` at it. The last
step of the transfer is a SIP REFER with a Replaces header, so the far end
must support that. A PBX does (FreeSWITCH, Asterisk, Kamailio with a media
server); a carrier's SIP trunk usually refuses it, and the bot then returns to
the caller.

## Limits

- **Once the bot has turned to the agent, the only way back to the caller is to
  cancel the transfer.** A bot that wants to tell the caller "still looking"
  cancels and starts the transfer again.
- **The agent has 30 seconds to answer.** After that the transfer fails and the
  bot is told.
- **The summary header.** The bot also sends its one-sentence summary to the
  agent as an `X-Summary` header on the call. Whether an agent's phone or
  desktop shows it depends on the PBX in between.
- **One transfer at a time**, and one call per bot process.

## Stop

```bash
docker compose -f freeswitch/docker-compose.yml down
```
