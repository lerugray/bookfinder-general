"""Run as: python -m bookfinder_general [doctor]

No argument: start the MCP server (the original behavior).
``doctor``: run the environment health check and exit with its status.
"""
import sys

if len(sys.argv) > 1 and sys.argv[1] == "doctor":
    from .doctor import run_doctor

    sys.exit(run_doctor())
else:
    from .mcp_server import run_server

    run_server()
