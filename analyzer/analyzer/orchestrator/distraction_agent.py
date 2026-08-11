# =============================================================================
# Distraction Agent
# =============================================================================
import random


class DistractionAgent:
    """Generates realistic workplace distractions to simulate real user behavior."""
    
    # Predefined distraction templates
    TEMPLATES = {
        "browser": [
            {"action": "check weather", "url": "https://weather.com", "duration": 8},
            {"action": "quick search", "url": "https://google.com", "duration": 12},
            {"action": "check news", "url": "https://news.ycombinator.com", "duration": 15},
            {"action": "look up information", "url": "https://wikipedia.org", "duration": 10},
            {"action": "check stock price", "url": "https://finance.yahoo.com", "duration": 8},
        ],
        "pdf": [
            {"action": "review document", "file": "~/Documents", "duration": 15},
            {"action": "check reference", "file": "~/Downloads", "duration": 10},
        ],
        "email": [
            {"action": "check inbox", "duration": 12},
            {"action": "read message", "duration": 8},
        ],
        "calculator": [
            {"action": "quick calculation", "duration": 5},
        ],
        "notes": [
            {"action": "jot down note", "duration": 8},
        ],
        "finder": [
            {"action": "browse files", "path": "~/Documents", "duration": 10},
            {"action": "search for file", "path": "~/Downloads", "duration": 12},
        ],
    }
    
    def __init__(self, os_ctrl: 'OSController', frequency: float = 0.2,
                 smart: bool = False, vlm: 'VLMVerifier' = None,
                 seed=None, rng=None):
        self.os = os_ctrl
        self.frequency = frequency  # Probability of distraction after each action
        self.smart = smart  # Use LLM for context-aware distractions
        self.vlm = vlm
        self.rng = rng or random.Random(seed)
        self.distractions_performed = []
        self.workflow_context = ""
        self.generated_distractions = []
        self.distraction_index = 0
    
    async def setup(self, workflow_name: str, workflow_desc: str = ""):
        """Setup context and generate smart distractions if enabled."""
        self.workflow_context = workflow_desc or workflow_name
        if self.smart and self.vlm:
            print("   💭 Generating context-aware distractions...")
            self.generated_distractions = await self.vlm.generate_distractions(
                self.workflow_context, count=10
            )
            if self.generated_distractions:
                print(f"   💭 Generated {len(self.generated_distractions)} smart distractions")
    
    def should_distract(self) -> bool:
        """Randomly decide if we should perform a distraction."""
        return self.rng.random() < self.frequency
    
    def get_next_distraction(self) -> dict:
        """Get next distraction (smart or random template)."""
        if self.smart and self.generated_distractions:
            # Use LLM-generated distractions
            if self.distraction_index < len(self.generated_distractions):
                d = self.generated_distractions[self.distraction_index]
                self.distraction_index += 1
                return d
        
        # Fall back to random template
        dist_type = self.rng.choice(list(self.TEMPLATES.keys()))
        template = self.rng.choice(self.TEMPLATES[dist_type])
        return {"type": dist_type, **template}
    
    async def perform_distraction(self, distraction: dict = None) -> bool:
        """Execute a distraction action."""
        if distraction is None:
            distraction = self.get_next_distraction()
        
        dist_type = distraction.get("type", "browser")
        action = distraction.get("action", "checking something")
        duration = distraction.get("duration", 10)
        
        print(f"\n   💭 DISTRACTION: {action}")
        
        try:
            if dist_type == "browser":
                await self._open_browser(distraction)
            elif dist_type == "pdf":
                await self._open_pdf(distraction)
            elif dist_type == "email":
                await self._check_email(distraction)
            elif dist_type == "calculator":
                await self._use_calculator(distraction)
            elif dist_type == "notes":
                await self._open_notes(distraction)
            elif dist_type == "finder":
                await self._browse_finder(distraction)
            
            # Record
            self.distractions_performed.append({
                "type": dist_type,
                "action": action,
                "timestamp": datetime.now().isoformat()
            })
            
            return True
        except Exception as e:
            print(f"   ⚠️  Distraction failed: {e}")
            return False
    
    async def _open_browser(self, d: dict):
        url = d.get("url", "https://google.com")
        duration = d.get("duration", 10)
        import subprocess
        
        if IS_WIN:
            os.startfile(url)
        elif IS_MAC:
            subprocess.Popen(["open", url])
        else:
            subprocess.Popen(["xdg-open", url])
        
        await asyncio.sleep(2)
        
        # Simulate reading
        for _ in range(int(duration / 3)):
            pyautogui.scroll(-2)
            await asyncio.sleep(1)
        
        # Close tab
        pyautogui.hotkey(MOD_KEY, "w")
        await asyncio.sleep(0.5)
    
    async def _open_pdf(self, d: dict):
        duration = d.get("duration", 10)
        import subprocess
        import glob
        
        pdfs = glob.glob(os.path.expanduser("~/Downloads/*.pdf")) + \
               glob.glob(os.path.expanduser("~/Documents/*.pdf"))
        if pdfs:
            pdf = self.rng.choice(pdfs)
            
            if IS_WIN:
                os.startfile(pdf)
            elif IS_MAC:
                subprocess.Popen(["open", pdf])
            else:
                subprocess.Popen(["xdg-open", pdf])
            
            await asyncio.sleep(2)
            
            # Scroll through
            for _ in range(int(duration / 2)):
                pyautogui.scroll(-3)
                await asyncio.sleep(0.5)
            
            # Close
            pyautogui.hotkey(MOD_KEY, "w")
        else:
            print("   (No PDFs found, skipping)")
    
    async def _check_email(self, d: dict):
        duration = d.get("duration", 10)
        import subprocess
        
        if IS_WIN:
            # Open default mail client
            try:
                os.startfile("mailto:")
            except Exception:
                subprocess.Popen(["start", "mailto:"], shell=True)
        elif IS_MAC:
            subprocess.Popen(["open", "-a", "Mail"])
        else:
            subprocess.Popen(["xdg-open", "mailto:"])
        
        await asyncio.sleep(3)
        await asyncio.sleep(duration - 3)
        
        # Hide/minimize
        if IS_WIN:
            pyautogui.hotkey("alt", "F4")
        else:
            pyautogui.hotkey(MOD_KEY, "h")
    
    async def _use_calculator(self, d: dict):
        duration = d.get("duration", 5)
        import subprocess
        
        if IS_WIN:
            subprocess.Popen(["calc.exe"])
        elif IS_MAC:
            subprocess.Popen(["open", "-a", "Calculator"])
        else:
            subprocess.Popen(["gnome-calculator"], stderr=subprocess.DEVNULL)
        
        await asyncio.sleep(1)
        
        # Type some numbers
        nums = [str(self.rng.randint(1, 999)) for _ in range(3)]
        ops = ["+", "-", "*"]
        for i, num in enumerate(nums):
            pyautogui.typewrite(num)
            if i < len(nums) - 1:
                pyautogui.press(self.rng.choice(ops))
        pyautogui.press("enter")
        
        await asyncio.sleep(duration)
        if IS_WIN:
            pyautogui.hotkey("alt", "F4")
        else:
            pyautogui.hotkey(MOD_KEY, "w")
    
    async def _open_notes(self, d: dict):
        duration = d.get("duration", 8)
        import subprocess
        
        if IS_WIN:
            subprocess.Popen(["notepad.exe"])
        elif IS_MAC:
            subprocess.Popen(["open", "-a", "Notes"])
        else:
            subprocess.Popen(["gedit"], stderr=subprocess.DEVNULL)
        
        await asyncio.sleep(2)
        
        # Type a quick note
        if IS_MAC:
            pyautogui.hotkey("command", "n")
            await asyncio.sleep(0.5)
        note = f"TODO: {d.get('action', 'follow up')}"
        pyautogui.typewrite(note, interval=0.05)
        
        await asyncio.sleep(duration - 3)
        if IS_WIN:
            pyautogui.hotkey("alt", "F4")
            await asyncio.sleep(0.3)
            pyautogui.press("tab")  # Move to "Don't Save"
            pyautogui.press("enter")
        else:
            pyautogui.hotkey(MOD_KEY, "h")  # Hide
    
    async def _browse_finder(self, d: dict):
        browse_path = d.get("path", "~/Documents")
        duration = d.get("duration", 10)
        import subprocess
        
        expanded = os.path.expanduser(browse_path)
        if IS_WIN:
            subprocess.Popen(["explorer", expanded])
        elif IS_MAC:
            subprocess.Popen(["open", expanded])
        else:
            subprocess.Popen(["xdg-open", expanded])
        
        await asyncio.sleep(2)
        
        # Browse around
        for _ in range(int(duration / 2)):
            pyautogui.press("down")
            await asyncio.sleep(0.3)
        
        await asyncio.sleep(1)
        if IS_WIN:
            pyautogui.hotkey("alt", "F4")
        else:
            pyautogui.hotkey(MOD_KEY, "w")
    
    def print_summary(self):
        if self.distractions_performed:
            print(f"\n💭 Distractions performed: {len(self.distractions_performed)}")
            for d in self.distractions_performed:
                print(f"   - {d['type']}: {d['action']}")
    
    def save_log(self, output_dir: str = "./logs") -> str:
        """Save distraction log to JSON file."""
        if not self.distractions_performed:
            return None
        
        os.makedirs(output_dir, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = os.path.join(output_dir, f"distractions_{timestamp}.json")
        
        log_data = {
            "session_timestamp": timestamp,
            "workflow_context": self.workflow_context,
            "mode": "smart" if self.smart else "random",
            "frequency": self.frequency,
            "total_distractions": len(self.distractions_performed),
            "distractions": self.distractions_performed
        }
        
        with open(log_path, "w") as f:
            json.dump(log_data, f, indent=2)
        
        print(f"   📄 Distraction log saved: {log_path}")
        return log_path
