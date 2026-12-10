#!/bin/bash
# Stops the background service and removes it from login items. Keeps your data.
LABEL="com.quanttrader.daemon"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null && echo "Stopped." || echo "Was not running."
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
