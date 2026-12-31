"""Bluetooth pairing agent for the Pi: makes it look like a car navi and accepts
the DS's pairing request (PIN 0000, or "just works").

Needs Linux, BlueZ, python3-dbus and python3-gi. Run as root:

    sudo python3 -m navi.pi_agent

NOT yet run on real hardware.
"""
from __future__ import annotations

import subprocess

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

AGENT_PATH = "/kuruma/agent"
AGENT_IFACE = "org.bluez.Agent1"
CLASS_OF_DEVICE = "0x200408"  # audio service, audio/video major, hands-free minor
NAVI_NAME = "NSZT-W62G"       # the Toyota unit's model number; the DS shows this name


class Agent(dbus.service.Object):
    def _trust(self, device: str) -> None:
        props = dbus.Interface(self.connection.get_object("org.bluez", device),
                               "org.freedesktop.DBus.Properties")
        props.Set("org.bluez.Device1", "Trusted", True)
        print("paired and trusted", device, flush=True)

    @dbus.service.method(AGENT_IFACE, in_signature="o", out_signature="s")
    def RequestPinCode(self, device):
        self._trust(device)
        return "0000"

    @dbus.service.method(AGENT_IFACE, in_signature="ou", out_signature="")
    def RequestConfirmation(self, device, passkey):
        self._trust(device)

    @dbus.service.method(AGENT_IFACE, in_signature="o", out_signature="")
    def RequestAuthorization(self, device):
        self._trust(device)

    @dbus.service.method(AGENT_IFACE, in_signature="os", out_signature="")
    def AuthorizeService(self, device, uuid):
        return

    @dbus.service.method(AGENT_IFACE, in_signature="", out_signature="")
    def Release(self):
        return

    @dbus.service.method(AGENT_IFACE, in_signature="", out_signature="")
    def Cancel(self):
        return


def main() -> None:
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()
    adapter = dbus.Interface(bus.get_object("org.bluez", "/org/bluez/hci0"),
                             "org.freedesktop.DBus.Properties")
    adapter.Set("org.bluez.Adapter1", "Powered", True)
    adapter.Set("org.bluez.Adapter1", "Alias", NAVI_NAME)
    adapter.Set("org.bluez.Adapter1", "DiscoverableTimeout", dbus.UInt32(0))
    adapter.Set("org.bluez.Adapter1", "Pairable", True)
    adapter.Set("org.bluez.Adapter1", "Discoverable", True)
    # BlueZ recomputes the class when services change, so set it last.
    subprocess.run(["hciconfig", "hci0", "class", CLASS_OF_DEVICE], check=True)

    Agent(bus, AGENT_PATH)
    manager = dbus.Interface(bus.get_object("org.bluez", "/org/bluez"),
                             "org.bluez.AgentManager1")
    manager.RegisterAgent(AGENT_PATH, "NoInputNoOutput")
    manager.RequestDefaultAgent(AGENT_PATH)
    print(f"discoverable as {NAVI_NAME}, class {CLASS_OF_DEVICE}; waiting for the DS", flush=True)
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
