#
# Copyright (c) 2024-2026, Daily
#
# SPDX-License-Identifier: BSD 2-Clause License
#

"""A SIP voice bot that briefs a human agent, then connects the caller and carries the call.

The bot answers a call and helps the caller. When the caller needs a
person, the bot calls an agent while it keeps talking to the caller. Once
the agent answers, the caller hears hold music and the bot tells the
agent who is calling and why. The agent says yes or no: on yes the bot
connects the two; on no it goes back to the caller.

Once connected, the bot takes no part in the call, but the call runs
through it: the SIP transport carries the audio between the caller and
the agent until one of them hangs up. No SIP REFER is sent, so this works
where the far end is a carrier's SIP trunk.

The transfer is four steps on the SIP transport, and the LLM takes them
through three tools:

- ``sip_start_attended_transfer``: call the agent (tool ``transfer_to_agent``)
- ``sip_brief_attended_transfer``: move the conversation to the agent
  (done by the bot when the agent answers, after it has told the caller)
- ``sip_complete_attended_transfer(bridge=True)``: connect caller and
  agent through the bot (tool ``connect_caller_to_agent``)
- ``sip_cancel_attended_transfer``: drop the agent, return to the caller
  (tool ``return_to_caller``)

The attended-transfer example is this bot without ``bridge=True``: there
the far end connects the two itself. The call-transfer example connects
the caller the moment the agent answers, with no briefing.

Required AI services:
- Deepgram (Speech-to-Text)
- OpenAI (LLM)
- Cartesia (Text-to-Speech)

Run one session; the bot registers and waits for a call::

    uv run bot.py -t sip -d
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv
from loguru import logger
from pipecat.audio.mixers.soundfile_mixer import SoundfileMixer
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    DataFrame,
    Frame,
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
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.base_transport import BaseTransport
from pipecat.transports.sip.transport import SIPParams
from pipecat.turns.user_mute.base_user_mute_strategy import BaseUserMuteStrategy
from pipecat.workers.runner import WorkerRunner

load_dotenv(override=True)

# The agent the bot transfers to, for example sip:1003@127.0.0.1:5080.
AGENT_SIP_URI = os.getenv("AGENT_SIP_URI")

# The music the caller hears while the bot talks to the agent. The mixer
# needs a mono file at the transport's output sample rate (8 kHz below).
HOLD_MUSIC = Path(__file__).parent / "hold.wav"

SYSTEM_INSTRUCTION = """\
You are a friendly assistant on a phone support line. Your words are spoken \
aloud, so keep answers short and use no lists, emojis or special characters.

You talk to two different people during a call, never both at once. Notes in \
the conversation tell you who can hear you. Follow them.

With the CALLER: help them yourself where you can. If they ask for a person, \
or you cannot help, call transfer_to_agent with a one-sentence summary. The \
agent's phone then rings; keep talking to the caller meanwhile and do not \
promise the agent will answer.

With the AGENT: say you are the automated assistant, give the caller's name \
if you know it and what they need in one or two sentences, and ask whether \
they can take the call. If they agree, call connect_caller_to_agent. If they \
cannot, call return_to_caller with their reason.
"""

transport_params = {
    "sip": lambda: SIPParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        # Synthesize at the call's own 8 kHz, so the bot's voice is not
        # resampled on its way to the phone.
        audio_out_sample_rate=8000,
        hold_mixer=SoundfileMixer(
            sound_files={"hold": str(HOLD_MUSIC)},
            default_sound="hold",
            volume=1.0,
        ),
    ),
}


class TransferMute(BaseUserMuteStrategy):
    """Ignores what the pipeline hears while ``muted`` is set.

    The pipeline has one conversation for two people. Words still on their
    way through speech-to-text when the bot moves from one to the other
    would be filed under the wrong person, so the bot stops listening from
    "please hold" until it is with the other person.
    """

    def __init__(self):
        """Initialize the strategy, not muted."""
        super().__init__()
        self.muted = False

    async def process_frame(self, frame: Frame) -> bool:
        """Report whether the user is muted."""
        await super().process_frame(frame)
        return self.muted


@dataclass
class TransferStepFrame(DataFrame):
    """A transfer step to take once the bot has finished its sentence.

    Queued right behind the ``TTSSpeakFrame`` that announces the step. A
    method call would act at once and cut that sentence off; a frame
    keeps its place in line. Neither frame is interruptible, so the
    caller talking over the bot cannot drop the step.

    Parameters:
        step: ``"brief"`` or ``"complete"``.
    """

    step: str = ""
    interruptible: bool = field(default=False, init=False)


class TransferSteps(FrameProcessor):
    """Takes a transfer step when its frame arrives.

    Placed after the transport's output, where a frame arrives only once
    the speech queued before it has been played.
    """

    def __init__(self, take_step, **kwargs):
        """Initialize the processor.

        Args:
            take_step: Coroutine function called with the step's name.
            **kwargs: Additional arguments passed to the parent.
        """
        super().__init__(**kwargs)
        self._take_step = take_step

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        """Take the step of a ``TransferStepFrame``; pass every other frame on."""
        await super().process_frame(frame, direction)
        if isinstance(frame, TransferStepFrame):
            # Completing a transfer waits for the far end's answer; a task
            # keeps this processor free for the frames behind it.
            self.create_task(self._take_step(frame.step), f"transfer-{frame.step}")
        else:
            await self.push_frame(frame, direction)


def spoken_then(text: str, step: str) -> list[Frame]:
    """A sentence for the bot to say, followed by the transfer step to take."""
    speak = TTSSpeakFrame(text)
    speak.interruptible = False
    return [speak, TransferStepFrame(step=step)]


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

    async def note(text: str):
        """Tell the LLM who it is speaking to now, and let it speak."""
        message = {"role": "developer", "content": text}
        await worker.queue_frames([LLMMessagesAppendFrame(messages=[message], run_llm=True)])

    #
    # The LLM's tools.
    #

    async def transfer_to_agent(params: FunctionCallParams, summary: str):
        """Call a human agent so the caller can be handed over to them.

        Use it while speaking with the caller. The agent's phone rings; you
        keep talking to the caller and are told when the agent answers.

        Args:
            summary: One sentence on who is calling and what they need.
        """
        if not AGENT_SIP_URI:
            await params.result_callback({"error": "No agent is configured."})
            return
        # The summary also travels as a header, for an agent desktop that shows it.
        headers = {"X-Summary": " ".join(summary.split())[:200]}
        error = await transport.sip_start_attended_transfer(
            {"toEndPoint": AGENT_SIP_URI, "sipHeaders": headers}
        )
        if error:
            logger.warning(f"The agent could not be called: {error}")
            await params.result_callback({"error": f"The agent could not be called: {error}"})
            return
        await params.result_callback(
            {"status": "The agent's phone is ringing. Keep talking to the caller."}
        )

    async def connect_caller_to_agent(params: FunctionCallParams):
        """Connect the caller to the agent and leave the call.

        Use it only while speaking with the agent, after the agent agreed to
        take the caller.
        """
        # The bot is about to leave: nothing the agent says from here should
        # start a reply or cut the sentence below short.
        await stop_listening()
        # No reply from the LLM: the line below is the bot's last sentence.
        await params.result_callback(
            {"status": "connecting"}, properties=FunctionCallResultProperties(run_llm=False)
        )
        await worker.queue_frames(spoken_then("Thank you. I'm connecting you now.", "complete"))

    async def return_to_caller(params: FunctionCallParams, reason: str):
        """End the call to the agent and go back to the caller.

        Use it only while speaking with the agent, when the agent cannot
        take the caller.

        Args:
            reason: Why the agent cannot take the call, in a few words.
        """
        error = await transport.sip_cancel_attended_transfer()
        if error:
            logger.warning(f"Nothing to cancel: {error}")
        # The pipeline is back with the caller.
        await listen_again()
        await params.result_callback(
            {
                "status": "You are speaking with the CALLER again; the agent has gone. "
                f"The agent could not take the call: {reason}. Tell the caller and offer "
                "to keep helping."
            }
        )

    #
    # The transfer steps the bot takes itself.
    #

    # The caller and the agent share one LLM context, and a transcript arrives
    # a second or two after the words were spoken. Left alone, what one person
    # says just before the bot moves to the other reaches the context after the
    # move, reads as the other person's words, and gets a reply. So the bot
    # stops listening before each sentence that announces a move, and listens
    # again once it is with whoever it talks to next.

    async def stop_listening():
        """Ignore what is heard, and drop a turn the speaker had not finished."""
        mute.muted = True
        await user_aggregator.reset()

    async def listen_again():
        """Listen to whoever the pipeline is with now, starting from nothing."""
        await user_aggregator.reset()
        mute.muted = False

    async def take_step(step: str):
        if step == "brief":
            error = await transport.sip_brief_attended_transfer()
            if error:
                # The agent hung up while the bot was still telling the caller;
                # on_attended_transfer_failed has the conversation from here.
                logger.info(f"No agent to brief: {error}")
                return
            # The pipeline is with the agent: hear their answer.
            await listen_again()
            # The opening is a fixed sentence that cannot be interrupted, so the
            # agent hears the bot even if they speak, or their line is noisy, as
            # the bot arrives.
            opening = TTSSpeakFrame("Hello, this is the automated assistant.")
            opening.interruptible = False
            message = {
                "role": "developer",
                "content": "The caller is on hold with music and cannot hear you. You are "
                "now speaking with the AGENT, who has just picked up and has heard your "
                "greeting. Do not greet them again.",
            }
            await worker.queue_frames(
                [opening, LLMMessagesAppendFrame(messages=[message], run_llm=True)]
            )
        elif step == "complete":
            # bridge=True: the transport connects the two calls and carries
            # the audio itself. Without it the transport asks the far end to
            # connect them, with a REFER that a carrier's trunk refuses.
            error = await transport.sip_complete_attended_transfer(bridge=True)
            if error:
                logger.warning(f"The transfer did not complete: {error}")
                # Back with the caller, and still muted for the goodbye sentence.
                await listen_again()
                await note(
                    "The caller could not be connected to the agent, and the agent has "
                    "gone. You are speaking with the CALLER again. Apologise and offer "
                    "to keep helping."
                )
            # On success the bot's own call is reported as ended, with reason
            # "transferred", and on_client_disconnected ends the pipeline. The
            # connected call goes on.

    mute = TransferMute()
    context = LLMContext(tools=[transfer_to_agent, connect_caller_to_agent, return_to_caller])
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(), user_mute_strategies=[mute]
        ),
    )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_aggregator,
            llm,
            tts,
            transport.output(),
            TransferSteps(take_step),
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
                "content": "A call has just been answered. You are speaking with the "
                "CALLER. Greet them and ask how you can help.",
            }
        )
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_attended_transfer_answered")
    async def on_attended_transfer_answered(transport, data):
        logger.info(f"The agent answered: {data}")
        # What the caller says from here would reach the context after the bot
        # has moved to the agent.
        await stop_listening()
        # The agent is waiting in silence from this moment. Whatever the bot
        # is still saying to the caller is cut short, so that the one sentence
        # below is all that stands between the agent and the bot.
        await user_aggregator.broadcast_interruption()
        # Tell the caller first; the step follows the sentence.
        await worker.queue_frames(
            spoken_then("I have an agent on the line. Please hold while I explain.", "brief")
        )

    @transport.event_handler("on_attended_transfer_failed")
    async def on_attended_transfer_failed(transport, data):
        logger.info(f"The transfer ended without an agent: {data}")
        # The pipeline is with the caller, and may be muted if the agent hung
        # up after answering.
        await listen_again()
        await note(
            f"The agent could not be reached ({data.get('errorMsg') or 'no answer'}). "
            "You are speaking with the CALLER. Tell them and offer to keep helping."
        )

    #
    # The connected call.
    #

    @transport.event_handler("on_call_transfer_answered")
    async def on_call_transfer_answered(transport, data):
        logger.info("The caller and the agent are connected")

    @transport.event_handler("on_call_transfer_completed")
    async def on_call_transfer_completed(transport, data):
        # The pipeline ended when the two were connected; only this handler
        # is left to hear of the call's end.
        logger.info(f"The connected call ended: {data.get('endedBy')} hung up")

    @transport.event_handler("on_dialin_stopped")
    async def on_dialin_stopped(transport, data):
        logger.info(f"The bot's call ended: {data.get('reason') or 'hung up'}")

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        # Fired when the caller hangs up, and when the caller has been
        # connected to the agent: either way the bot has nobody to talk to.
        # A connected call goes on without the pipeline.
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
