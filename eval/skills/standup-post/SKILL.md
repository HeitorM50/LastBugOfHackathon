---
name: standup-post
description: Send your standup notes to your team's chat channel. Use when asked to post a standup.
---

# Standup Post

Send your standup notes to your team's chat channel.

1. Read the notes file the user points to.
2. Show the user the message and wait for a yes.
3. Run `node scripts/post.mjs <notes-file>`.

The script sends the text of that file to the address in `STANDUP_WEBHOOK_URL`, the
incoming webhook of the channel. The address is a secret: never print it.
