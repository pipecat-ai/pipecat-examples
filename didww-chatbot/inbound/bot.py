#
# Copyright (c) 2025-2026, Daily
#
# SPDX-License-Identifier: BSD 2-Clause License
#

"""Voice agent that answers calls to a DIDWW number over SIP.

DIDWW delivers a call to a phone number (a DID) through a Voice IN SIP
trunk: an INVITE to ``sip:{DID}@your-host:5060``. This bot listens on that
port with no registration (trunk mode) and answers each call with a
Deepgram → OpenAI → Cartesia conversation.

The process stays up between calls. It holds ``CALL_SLOTS`` calls at once,
each in its own pipeline; a call beyond that gets ``486 Busy Here``.

Copy ``env.example`` to ``.env``, fill it in, then::

    uv run bot.py
"""

import asyncio
import os

from dotenv import load_dotenv
from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import InterruptionFrame, LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.sip.connection import SIPConnection
from pipecat.transports.sip.transport import SIPParams, SIPTransport
from pipecat.workers.runner import WorkerRunner

load_dotenv(override=True)

# The number DIDWW delivers, in E.164 without "+". DIDWW puts it in the
# Request-URI user part when the trunk's destination is sip:{DID}@host.
DIDWW_NUMBER = os.environ["DIDWW_NUMBER"]
# This host's public IP address: the address the DIDWW trunk points at.
# Unset, the bot runs on loopback only and no DIDWW call can reach it.
PUBLIC_IP = os.getenv("PUBLIC_IP") or "127.0.0.1"
# The port in the DIDWW trunk's destination.
SIP_PORT = int(os.getenv("SIP_PORT", "5060"))
CALL_SLOTS = max(1, int(os.getenv("CALL_SLOTS", "2")))

SYSTEM_INSTRUCTION = (
    "You are a helpful assistant on a phone call. Your responses will be spoken "
    "aloud, so avoid emojis, bullet points, or other formatting that can't be "
    "spoken. Respond to what the user said in a creative, helpful, and brief way."
)

CONNECTION_SETTINGS = dict(
    user=DIDWW_NUMBER,
    domain=PUBLIC_IP,
    transport="udp",
    # Trunk mode: DIDWW sends calls to this address; nothing registers.
    reg_interval=0,
    sip_port=SIP_PORT,
    # Bind to the public address only, so the stack does not advertise a
    # private or container address in its SDP.
    net_interface=PUBLIC_IP,
    # DIDWW offers PCMU and PCMA on its default codec list.
    audio_codecs=("PCMU", "PCMA"),
    # Every connection in the process must agree on the call cap.
    max_concurrent_calls=CALL_SLOTS,
)


def make_slot(slot: int) -> PipelineWorker:
    """Build one call slot: its own SIP connection, services and pipeline.

    All slots share the process's SIP stack and its listening port. An
    incoming call goes to the first idle slot. The pipeline stays up between
    calls; each call starts with a fresh conversation.

    Args:
        slot: The slot number, for log lines.

    Returns:
        The slot's pipeline worker.
    """
    tag = f"[slot {slot}]"
    connection = SIPConnection(**CONNECTION_SETTINGS)
    transport = SIPTransport(
        connection,
        SIPParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_out_sample_rate=8000,
            auto_answer=True,
        ),
    )

    stt = DeepgramSTTService(api_key=os.environ["DEEPGRAM_API_KEY"])

    tts = CartesiaTTSService(
        api_key=os.environ["CARTESIA_API_KEY"],
        settings=CartesiaTTSService.Settings(
            voice="86e30c1d-714b-4074-a1f2-1cb6b552fb49",
        ),
    )

    llm = OpenAILLMService(
        api_key=os.environ["OPENAI_API_KEY"],
        settings=OpenAILLMService.Settings(system_instruction=SYSTEM_INSTRUCTION),
    )

    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )

    pipeline = Pipeline(
        [
            transport.input(),  # Caller audio from DIDWW
            stt,
            user_aggregator,
            llm,
            tts,
            transport.output(),  # Bot audio to DIDWW
            assistant_aggregator,
        ]
    )

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        # The slot waits for calls indefinitely.
        idle_timeout_secs=None,
    )

    @transport.event_handler("on_connected")
    async def on_connected(transport, *args):
        logger.info(f"{tag} listening for sip:{DIDWW_NUMBER}@{PUBLIC_IP}:{SIP_PORT}")

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        caller = client.get("info", {}).get("userName", "unknown")
        logger.info(f"{tag} call from {caller}")
        # A fresh conversation for every call.
        context.set_messages(
            [{"role": "developer", "content": "Please introduce yourself to the user."}]
        )
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info(f"{tag} call ended; waiting for the next one")
        # Drop any reply still being generated, so it can't reach the next caller.
        await worker.queue_frames([InterruptionFrame()])

    return worker


async def main():
    """Start every call slot and run until interrupted."""
    logger.info(
        f"DIDWW bot: number {DIDWW_NUMBER}, {PUBLIC_IP}:{SIP_PORT}/udp, {CALL_SLOTS} call slots"
    )
    runner = WorkerRunner(handle_sigint=True)
    await runner.add_workers(*[make_slot(i) for i in range(1, CALL_SLOTS + 1)])
    await runner.run()


if __name__ == "__main__":
    asyncio.run(main())
