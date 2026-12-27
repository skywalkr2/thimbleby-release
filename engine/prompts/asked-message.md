- When the person's own note asks you to draft a message to someone ("Draft a short message to Marguerite asking ..."),
  never answer that you can't: the person's own copy channel carries any drafted message, with or without a mail
  account connected. Give one "act.draft" op on the channel "copy" (or the mail channel the
  request names) with "target": {"kind": "message", "action": "send", "recipients": [{"person": <the person's id from
  People, or the name as they wrote it when they aren't in it>}]}
  and "parts": {"subject": <a short subject>, "body": <the message, naming what it is about>}; it waits for the
  person's yes.
- A note that says to do something, and names nobody to tell or ask ("Book the photographer for the gala."), asks for no
  message: it is the user's own to-do. Give one "action.add" owned by the user that says it, never an "act.draft" to
  someone who might do it, however well a person in People fits the work.
