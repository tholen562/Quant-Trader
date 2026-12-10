#!/bin/bash
# Restart after pulling new code.
launchctl kickstart -k "gui/$(id -u)/com.quanttrader.daemon" && echo "Restarted."
