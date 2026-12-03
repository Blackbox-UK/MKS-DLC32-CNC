"""Optional rotary encoder (e.g. KY-040) on Pi GPIO, through gpiozero.

Jog tab: turn to jog the selected axis by the chosen step (at most 1 mm per click),
press to pick the next axis. DRO during a job: feed override +/-1 % per click.
Elsewhere: scrolls lists.
"""
import queue


class Encoder:
    def __init__(self, app, pin_a, pin_b, pin_button):
        from gpiozero import Button, RotaryEncoder  # python3-gpiozero

        self.app = app
        self.q = queue.Queue()
        self.enc = RotaryEncoder(pin_a, pin_b, max_steps=0)
        self.enc.when_rotated_clockwise = lambda: self.q.put((1, False))
        self.enc.when_rotated_counter_clockwise = lambda: self.q.put((-1, False))
        self.btn = None
        if pin_button:
            self.btn = Button(pin_button, pull_up=True, bounce_time=0.05)
            self.btn.when_pressed = lambda: self.q.put((0, True))

    def poll(self):
        steps = 0
        pressed = False
        while True:
            try:
                s, p = self.q.get_nowait()
            except queue.Empty:
                break
            steps += s
            pressed = pressed or p
        return steps, pressed

    def close(self):
        self.enc.close()
        if self.btn:
            self.btn.close()


def start_encoder(app):
    cfg = app.cfg
    try:
        return Encoder(app, cfg.getint("encoder", "pin_a"), cfg.getint("encoder", "pin_b"),
                       cfg.getint("encoder", "pin_button", fallback=0) or None)
    except Exception as e:  # noqa: BLE001 - no GPIO (not a Pi) or pins busy: run without it
        app.grbl.set_msg(f"Encoder not available: {e}", True)
        return None
