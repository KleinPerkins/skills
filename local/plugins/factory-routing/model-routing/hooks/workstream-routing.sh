#!/bin/sh
# Provide routing instructions only. Factory retains all tool permissions.
cat <<'JSON'
{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"Factory routing: For shareable actionable assignments in a Workstream, coordinate with GPT-6.2 Sol through ChatGPT. Use Factory’s normal Workstream agent spawn on the local machine, and instruct that regular agent to load route-work and call the Task tool directly (not from Script) for the approved classifier and specialists. Relay the child results and observed model identities. Do not start a second local job until the previous one returns. Do not submit private files or identifiers to the classifier. Escalate a local provider/model failure. This package provides no cloud coding route, and any exception requires explicit operator consent and a separate operator-started session. Keep Mission defaults and simple conversational turns as selected."}}
JSON
