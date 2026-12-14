"""Drive the Calamares window over AT-SPI; run in the live session by live-smoke.py --install.

Each argument is one step, run in order; a step that cannot finish exits non-zero:
  next-until:ROLE=NAME   press Next until a widget with this role and name is shown
  press:ROLE=NAME        press a shown widget once it is enabled
  enabled:ROLE=NAME      wait until the shown widget is enabled
  disabled:ROLE=NAME     the shown widget becomes disabled within 5 s
  focus:ROLE             focus the first shown widget with this role
  fill:ROLE=TEXT         set the text of every shown widget with this role
  wait:ROLE=NAME|ROLE=NAME...  wait for the first target; any other one shown fails the step
A NAME ending in * matches by prefix. Calamares runs as root, so it must be started
with AT_SPI_BUS_ADDRESS pointing at the session's accessibility bus.
"""

import sys
import time

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib

SHOWING, SENSITIVE = Atspi.StateType.SHOWING, Atspi.StateType.SENSITIVE
# The installation itself; every other step waits for a page or a widget.
INSTALL_SECONDS, STEP_SECONDS = 1800, 120


def calamares():
    desktop = Atspi.get_desktop(0)
    for index in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(index)
        if app is not None and app.get_name() == "calamares":
            return app
    return None


def shown(node):
    for index in range(node.get_child_count()):
        child = node.get_child_at_index(index)
        if child is not None and child.get_state_set().contains(SHOWING):
            yield child
            yield from shown(child)


def matching(target):
    role, _, name = target.partition("=")
    app = calamares()
    if app is None:
        return []
    found = []
    for node in shown(app):
        label = node.get_name() or ""
        if node.get_role_name() == role and (
                not name or label == name or (name.endswith("*") and label.startswith(name[:-1]))):
            found.append(node)
    return found


def until(condition, seconds, what):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            result = condition()
        except GLib.Error:  # a widget went away while the page changed
            result = None
        if result:
            return result
        time.sleep(1)
    sys.exit(f"calamares-drive: timeout: {what}")


def enabled(target):
    return [node for node in matching(target) if node.get_state_set().contains(SENSITIVE)]


def first_shown(targets):
    for target in targets:
        if matching(target):
            return target
    return None


for step in sys.argv[1:]:
    kind, _, target = step.partition(":")
    if kind == "next-until":
        def pressed_into(target=target):
            if matching(target):
                return True
            for button in enabled("button=Next"):
                button.do_action(0)
            return False
        until(pressed_into, STEP_SECONDS, step)
    elif kind == "press":
        until(lambda target=target: enabled(target), STEP_SECONDS, step)[0].do_action(0)
    elif kind == "enabled":
        until(lambda target=target: enabled(target), STEP_SECONDS, step)
    elif kind == "disabled":
        # A few seconds for the state change to reach the bus; still enabled after that fails.
        until(lambda target=target: matching(target) and not enabled(target), 5, step)
    elif kind == "focus":
        node = until(lambda target=target: matching(target), STEP_SECONDS, step)[0]
        Atspi.Component.grab_focus(node)
    elif kind == "fill":
        role, _, text = target.partition("=")
        for node in until(lambda role=role: matching(role), STEP_SECONDS, step):
            Atspi.EditableText.set_text_contents(node, text)
    elif kind == "wait":
        targets = target.split("|")
        found = until(lambda targets=targets: first_shown(targets), INSTALL_SECONDS, step)
        if found != targets[0]:
            sys.exit(f"calamares-drive: shown: {found}")
    else:
        sys.exit(f"calamares-drive: unknown step {step!r}")
    print(f"ok {step}", flush=True)
