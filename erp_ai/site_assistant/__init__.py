"""Site Assistant: people type "AI ..." in Raven and the bot answers from the ERP.

- parser: turns a message into a command (keywords, period, project, name). No AI model: fixed rules.
- commands: what each command looks up and how it is shown.
- bot: the Raven hook, access check, and where the answer goes (in the group or privately).
- employee: registers the bot with the AI employees framework of construction_management.

Access: the asker's own ERP roles, companies and projects decide what is answered, as for Claude,
but the "AI Assistant User" role is not needed because nothing leaves the ERP.
"""
