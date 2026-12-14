#
# Copyright (c) 2024-2026, Daily
#
# SPDX-License-Identifier: BSD 2-Clause License
#

"""A SIP voice bot that transfers a caller to a human agent and carries the call itself.

The bot answers a call and helps the caller. When the caller needs a
person, the bot says so, calls an agent, and connects the two when the
agent answers. The caller hears a ring tone meanwhile. The bot then takes
no part in the call, but the call runs through it: the SIP transport
carries the audio between the caller and the agent until one of them
hangs up. If the agent cannot be reached, the bot is back with the caller.

The transfer is one frame on the SIP transport, queued by the LLM's one
tool:

- ``SIPCallTransferFrame``: transfer the caller once the sentence before
  it has been spoken (tool ``transfer_to_agent``)

and its outcome arrives as events: ``on_call_transfer_answered``,
``on_client_disconnected`` (the bot's part in the call is over) and
``on_call_transfer_completed``.

No SIP REFER is sent, so this works where the far end is a carrier's SIP
trunk. For a transfer that asks the far end to connect the two itself,
see the attended-transfer example.

Required AI services:
- Deepgram (Speech-to-Text)
- OpenAI (LLM)
- Cartesia (Text-to-Speech)

Run one session; the bot registers and waits for a call::

    uv run bot.py -t sip -d
"""

import os

from dotenv import load_dotenv
from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    FunctionCallResultProperties,
    LLMMessagesAppendFrame,
    LLMRunFrame,
    TTSSpeakFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.base_transport import BaseTransport
from pipecat.transports.sip.transport import SIPCallTransferFrame, SIPParams
from pipecat.workers.runner import WorkerRunner

load_dotenv(override=True)

# The agent the bot transfers to, for example sip:1003@127.0.0.1:5080.
AGENT_SIP_URI = os.getenv("AGENT_SIP_URI")

SYSTEM_INSTRUCTION = """\
You are a friendly assistant on a phone support line. Your words are spoken \
aloud, so keep answers short and use no lists, emojis or special characters.

Help the caller yourself where you can. If they ask for a person, or you \
cannot help, call transfer_to_agent with a one-sentence summary. Do not \
announce the transfer yourself: the caller is told as it starts.

A note in the conversation tells you if the agent could not be reached. Tell \
the caller, and offer to keep helping or to try the agent again.
"""

transport_params = {
    "sip": lambda: SIPParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        # Synthesize at the call's own 8 kHz, so the bot's voice is not
        # resampled on its way to the phone.
        audio_out_sample_rate=8000,
        # While the agent's phone rings the caller hears a ring tone. For
        # music instead, set hold_mixer to a SoundfileMixer here, as the
        # attended-transfer example does.
    ),
}


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments) -> None:
    """Run the voice bot for one call.

    Args:
        transport: The SIP transport; the pipeline's start registers it.
        runner_args: Runner session arguments.
    """
    stt = DeepgramSTTService(api_key=os.getenv("DEEPGRAM_API_KEY"))
    tts = CartesiaTTSService(
        api_key=os.getenv("CARTESIA_API_KEY"),
        settings=CartesiaTTSService.Settings(
            voice=os.getenv("CARTESIA_VOICE_ID", "86e30c1d-714b-4074-a1f2-1cb6b552fb49"),
        ),
    )
    llm = OpenAILLMService(
        api_key=os.getenv("OPENAI_API_KEY"),
        settings=OpenAILLMService.Settings(
            model=os.getenv("OPENAI_MODEL", "gpt-4.1"),
            system_instruction=SYSTEM_INSTRUCTION,
        ),
    )

    async def transfer_to_agent(params: FunctionCallParams, summary: str):
        """Transfer the caller to a human agent.

        The caller is told, the agent's phone rings, and the two are
        connected when the agent answers. You are told if the agent could
        not be reached.

        Args:
            summary: One sentence on who is calling and what they need.
        """
        if not AGENT_SIP_URI:
            await params.result_callback({"error": "No agent is configured."})
            return
        settings = {
            "toEndPoint": AGENT_SIP_URI,
            # The name the agent's phone shows. The address beside it stays
            # the bot's own account.
            "callerName": "Support assistant",
            # The summary travels as a header, for an agent desktop that shows it.
            "sipHeaders": {"X-Summary": " ".join(summary.split())[:200]},
            # If the agent is not reached the bot is back with the caller.
            # Without this the caller's call ends.
            "returnOnFailure": True,
        }
        # A sentence, then the transfer. The frame waits for the sentence to
        # be spoken, and neither is dropped if the caller talks over it.
        speak = TTSSpeakFrame("I'm connecting you to an agent now. Please stay on the line.")
        speak.interruptible = False
        transfer = SIPCallTransferFrame(settings=settings)
        transfer.interruptible = False
        # No reply from the LLM: the sentence above is all the caller hears.
        await params.result_callback(
            {"status": "transferring"}, properties=FunctionCallResultProperties(run_llm=False)
        )
        await worker.queue_frames([speak, transfer])

    context = LLMContext(tools=[transfer_to_agent])
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_aggregator,
            llm,
            tts,
            transport.output(),
            assistant_aggregator,
        ]
    )

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
    )
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    @transport.event_handler("on_dialin_ready")
    async def on_dialin_ready(transport, address):
        logger.info(f"Registered as {address}; waiting for a call")

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Caller connected")
        context.add_message(
            {
                "role": "developer",
                "content": "A call has just been answered. Greet the caller and ask "
                "how you can help.",
            }
        )
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_call_transfer_initiated")
    async def on_call_transfer_initiated(transport, data):
        logger.info(f"Calling the agent: {data['toEndPoint']}")

    @transport.event_handler("on_call_transfer_answered")
    async def on_call_transfer_answered(transport, data):
        logger.info("The agent answered; the caller and the agent are connected")

    @transport.event_handler("on_call_transfer_completed")
    async def on_call_transfer_completed(transport, data):
        if data["completeStatus"] == "completed":
            # The pipeline ended when the two were connected; only this
            # handler is left to hear of the call's end.
            logger.info(f"The transferred call ended: {data['endedBy']} hung up")
            return
        # The agent was not reached, and returnOnFailure put the bot back
        # with the caller.
        reason = data.get("sipReasonPhrase") or data.get("errorMsg") or "no answer"
        logger.info(f"The agent could not be reached: {reason}")
        message = {
            "role": "developer",
            "content": f"The agent could not be reached ({reason}). You are speaking "
            "with the caller again. Tell them and offer to keep helping.",
        }
        await worker.queue_frames([LLMMessagesAppendFrame(messages=[message], run_llm=True)])

    @transport.event_handler("on_dialin_stopped")
    async def on_dialin_stopped(transport, data):
        logger.info(f"The bot's call ended: {data.get('reason') or 'hung up'}")

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        # Fired when the caller hangs up, and when the caller has been
        # connected to the agent: either way the bot has nobody to talk to.
        # A transferred call goes on without the pipeline.
        logger.info("The bot is out of the call")
        await worker.cancel()

    await runner.run()


async def bot(runner_args: RunnerArguments):
    """Entry point the runner calls for each session."""
    transport = await create_transport(runner_args, transport_params)
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
