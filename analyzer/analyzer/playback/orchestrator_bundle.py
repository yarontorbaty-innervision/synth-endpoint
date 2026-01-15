"""
Standalone Orchestrator for bundled Electron apps.

This module is designed to be compiled with PyInstaller into a standalone
executable that can be bundled with generated Electron apps.

Usage (when bundled):
    ./orchestrator --workflow workflow.json --app-url http://localhost:3456
    
The orchestrator will:
1. Connect to the Electron app
2. Read the workflow
3. Execute all actions with real mouse/keyboard control
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

# Import the playback components
try:
    from analyzer.playback.coordinated_player import CoordinatedPlayer
    from analyzer.playback.os_controller import OSController
    from analyzer.models.workflow import WorkflowDefinition
except ImportError:
    # When running as bundled executable, use relative imports
    import os
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from coordinated_player import CoordinatedPlayer
    from os_controller import OSController
    

def load_workflow(workflow_path: str) -> dict:
    """Load workflow from JSON file."""
    with open(workflow_path, 'r') as f:
        return json.load(f)


async def run_orchestrator(workflow_path: str, app_url: str, speed: float = 1.0):
    """Run the orchestrator to play back a workflow."""
    print(f"🎮 Synth Endpoint Orchestrator")
    print(f"   Workflow: {workflow_path}")
    print(f"   App URL: {app_url}")
    print(f"   Speed: {speed}x")
    print()
    
    # Load workflow
    workflow = load_workflow(workflow_path)
    print(f"📋 Loaded workflow: {workflow.get('name', 'Unknown')}")
    print(f"   Screens: {len(workflow.get('screens', []))}")
    print(f"   Actions: {len(workflow.get('actions', []))}")
    print()
    
    # Create player
    player = CoordinatedPlayer(
        workflow=workflow,
        app_url=app_url,
        speed=speed
    )
    
    # Connect to app
    print("🔌 Connecting to Electron app...")
    try:
        await player.connect()
        print("   ✓ Connected")
    except Exception as e:
        print(f"   ✗ Failed to connect: {e}")
        print("\n   Make sure the Electron app is running!")
        return False
    
    # Focus window
    print("\n🪟 Focusing app window...")
    await player.focus_window()
    
    # Countdown
    print("\n⏱️  Starting playback in 3 seconds...")
    print("   Move mouse to corner to abort (failsafe)")
    for i in range(3, 0, -1):
        print(f"   {i}...")
        time.sleep(1)
    
    # Play workflow
    print("\n▶️  Playing workflow...")
    print("-" * 50)
    
    try:
        await player.play_workflow()
        print("-" * 50)
        print("\n✅ Playback complete!")
        return True
    except Exception as e:
        print(f"\n❌ Playback error: {e}")
        return False


def main():
    parser = argparse.ArgumentParser(
        description='Synth Endpoint Orchestrator - Real mouse/keyboard control'
    )
    parser.add_argument(
        '--workflow', '-w',
        type=str,
        required=True,
        help='Path to workflow JSON file'
    )
    parser.add_argument(
        '--app-url', '-u',
        type=str,
        default='http://localhost:3456',
        help='URL of the Electron app (default: http://localhost:3456)'
    )
    parser.add_argument(
        '--speed', '-s',
        type=float,
        default=1.0,
        help='Playback speed multiplier (default: 1.0)'
    )
    parser.add_argument(
        '--delay', '-d',
        type=float,
        default=0,
        help='Initial delay before starting (seconds)'
    )
    
    args = parser.parse_args()
    
    if args.delay > 0:
        print(f"Waiting {args.delay} seconds before starting...")
        time.sleep(args.delay)
    
    # Run orchestrator
    success = asyncio.run(run_orchestrator(
        workflow_path=args.workflow,
        app_url=args.app_url,
        speed=args.speed
    ))
    
    sys.exit(0 if success else 1)


if __name__ == '__main__':
    main()
