# =============================================================================
# Main
# =============================================================================
import argparse
import asyncio
import json
import math
import os
import sys
import time

from .vlm_verifier import gemini_model_rates


def sample_rate_argument(value: str) -> float:
    """Argparse converter for finite sample rates in the inclusive range [0, 1]."""
    try:
        sample_rate = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "must be a finite number between 0.0 and 1.0"
        ) from exc
    if not math.isfinite(sample_rate) or not 0.0 <= sample_rate <= 1.0:
        raise argparse.ArgumentTypeError(
            "must be a finite number between 0.0 and 1.0"
        )
    return sample_rate


async def run(args):
    os.environ["SYNTH_GEMINI_MODEL"] = args.gemini_model
    os.environ["SYNTH_VLM_SAMPLE_RATE"] = str(args.verify_sample_rate)
    if args.llm_usage_path:
        os.environ["SYNTH_LLM_USAGE_PATH"] = args.llm_usage_path
    api_key = os.environ.get("GEMINI_API_KEY")
    requires_gemini = (
        (args.verify and args.provider == "gemini") or args.smart_distractions
    )
    if requires_gemini:
        try:
            gemini_model_rates(args.gemini_model)
        except ValueError as exc:
            print(f"❌ {exc}")
            return False
    if requires_gemini and not api_key:
        print("❌ Gemini API key required. Set GEMINI_API_KEY in the environment.")
        return False

    print(f"🎮 Synth Endpoint Orchestrator")
    print(f"   Workflow: {args.workflow}")
    print(f"   Speed: {args.speed}x")
    print(f"   Mode: {'VERIFIED' if args.verify else 'SIMPLE'}")
    if args.verify:
        print(f"   Provider: {args.provider}")
    if args.distractions:
        mode = "SMART" if args.smart_distractions else "RANDOM"
        print(f"   💭 Distractions: {mode} ({int(args.distraction_freq * 100)}% chance)")
    if args.loop:
        print(f"   🔄 Loop: ENABLED (continuous)")

    with open(args.workflow) as f:
        workflow = json.load(f)

    behavior_profile = resolve_behavior_profile(workflow, args.behavior_profile)
    behavior_seed = resolve_behavior_seed(workflow, args.behavior_seed)
    print(f"\n📋 {workflow.get('name', 'Workflow')}")
    print(f"   Screens: {len(workflow.get('screens', []))}")
    print(f"   Human behavior: {behavior_profile} (seed {behavior_seed})")
    if args.no_typos:
        print("   Typo simulation: disabled")

    # Resolve output directory: --output takes priority, then --screenshots, then temp
    if args.output:
        import os as _os
        screenshots_dir = args.output
        _os.makedirs(screenshots_dir, exist_ok=True)
        print(f"   📁 Output: {screenshots_dir}")
    else:
        screenshots_dir = args.screenshots  # may be None; constructors handle that

    loop_count = 0
    while True:
        loop_count += 1

        if args.loop and loop_count > 1:
            print(f"\n{'='*50}")
            print(f"🔄 LOOP #{loop_count}")
            print(f"{'='*50}")

        if args.verify:
            player = VerifiedOrchestrator(
                workflow, args.app_url, args.speed,
                args.provider, api_key, args.retries, screenshots_dir,
                args.distractions, args.distraction_freq, args.smart_distractions,
                behavior_profile=behavior_profile,
                behavior_seed=behavior_seed,
                no_typos=args.no_typos,
            )
        else:
            player = SimplePlayer(
                workflow, args.app_url, args.speed,
                args.distractions, args.distraction_freq, args.smart_distractions, api_key,
                screenshots_dir,
                behavior_profile=behavior_profile,
                behavior_seed=behavior_seed,
                no_typos=args.no_typos,
            )

        print("\n🔌 Connecting...")
        try:
            await player.connect()
        except Exception as e:
            print(f"❌ Cannot connect: {e}")
            if args.loop:
                print("   Retrying in 5 seconds...")
                await asyncio.sleep(5)
                continue
            return False

        await player.focus_window()

        if loop_count == 1:
            print("\n⏱️  Starting in 3...")
            for i in range(3, 0, -1):
                print(f"   {i}...")
                time.sleep(1)

        print("\n▶️  Playing...")
        await player.play()

        if args.verify:
            player.print_summary()
            if args.cleanup:
                player.cleanup_screenshots(keep_failures=True)

        if not args.loop:
            break

        print("\n✅ Loop complete! Restarting...")
        await asyncio.sleep(2)  # Brief pause between loops

    print("\n✅ Complete!")
    return True


def build_parser():
    class EnvironmentOnlyArgumentParser(argparse.ArgumentParser):
        def parse_known_args(self, args=None, namespace=None):
            arguments = list(sys.argv[1:] if args is None else args)
            if any(
                argument.startswith(("--api-key", "--gemini-key", "-k"))
                for argument in arguments
            ):
                self.error(
                    "API key arguments are not supported; "
                    "set GEMINI_API_KEY in the environment"
                )
            return super().parse_known_args(arguments, namespace)

    parser = EnvironmentOnlyArgumentParser(
        description='Synth Orchestrator with VLM Verification & Distractions'
    )
    parser.add_argument('--workflow', '-w', required=True, help='Workflow JSON file')
    parser.add_argument('--app-url', '-u', default='http://localhost:9876')
    parser.add_argument('--speed', '-s', type=float, default=1.0)
    parser.add_argument('--verify', '-v', action='store_true', help='Enable VLM verification')
    parser.add_argument('--provider', '-p', choices=['local', 'gemini'], default='local')
    parser.add_argument('--gemini-model', default='gemini-3.5-flash-lite', help='Gemini model used for verification')
    parser.add_argument(
        '--verify-sample-rate',
        type=sample_rate_argument,
        default=0.10,
        help='Fraction of verification calls sent to the VLM',
    )
    parser.add_argument('--llm-usage-path', default=None, help='Append per-call token and cost records to this JSONL file')
    parser.add_argument('--retries', '-r', type=int, default=3, help='Max retries per action')
    parser.add_argument('--output', '-o', default=None, help='Session output directory for screenshots and logs')
    parser.add_argument('--screenshots', default=None, help='Screenshots directory (default: system temp)')
    parser.add_argument('--cleanup', '-c', action='store_true', help='Clean up screenshots after session (keeps failures)')
    parser.add_argument('--loop', '-l', action='store_true', help='Loop continuously (restart when finished)')
    # Distraction options
    parser.add_argument('--distractions', '-d', action='store_true', help='Enable random distractions')
    parser.add_argument('--distraction-freq', '-f', type=float, default=0.2, help='Distraction frequency 0.0-1.0')
    parser.add_argument('--smart-distractions', action='store_true', help='Use LLM for context-aware distractions')
    # Human input behavior
    parser.add_argument(
        '--behavior-profile',
        choices=BEHAVIOR_PROFILES,
        default=None,
        help='Human input profile (default: infer normal when workflow enables humanization)',
    )
    parser.add_argument(
        '--behavior-seed',
        default=None,
        help='Seed override (default: catalog variation_seed or workflow id)',
    )
    parser.add_argument(
        '--no-typos',
        action='store_true',
        help='Disable corrected typo simulation in normal/careful profiles',
    )
    # Cross-platform pause support
    parser.add_argument('--pause-flag', default=None, help='Path to pause flag file (for Windows pause/resume)')
    return parser


def main():
    args = build_parser().parse_args()

    # Setup cross-platform pause if flag path provided
    if args.pause_flag:
        set_pause_flag_path(args.pause_flag)

    success = asyncio.run(run(args))
    sys.exit(0 if success else 1)


if __name__ == '__main__':
    main()
