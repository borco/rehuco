"""rehuco-node: the local node, a process the agent runs beside itself for as long as it runs (#506).

The node keeps a heartbeat file and a log under the folder it shares with the agent, and stops when the agent does.
It serves HTTPS with a certificate of its own, on this computer and on the addresses it was told to listen on: its
``/status`` answers anyone, and everything else asks for the agent's token (#515) or the session of a device logged in
with a one-time password (#422). The agent's Local Node page turns it on and off, says where it listens and shows
whether it runs. A logged-in browser gets the user's bookmarks, the tutorials they viewed last and each tutorial's page
(#440, #797).
"""

__version__ = "0.5.3"

__all__ = ["__version__"]
