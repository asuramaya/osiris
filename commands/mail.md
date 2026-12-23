Call the osiris MCP tool `inbox` with peek=true, render='text' (mount with cwd + $CLAUDE_JOB_DIR if not mounted) and tell the reader what is there. When the mailbox text already came with the prompt, answer from it and call nothing.

HOW TO ANSWER: plain words, short. First what needs an answer (who asks, what they want, since when), then the rest in a line or two, grouped by sender, leaving out what you have already dealt with and saying so. Give a message's number only where the reader needs it. An empty mailbox is one sentence.

A peek leases nothing; SETTLE straight from it: send(reply_to=<id>) or inbox(ack=[ids shown]). Only deeper handling warrants a non-peek read (leases an hour).

WHOSE TAB THIS IS DECIDES WHO SAYS GO: in the OPERATOR's own tab, act only at the operator's word. In a WORKER's tab (you hold a seat with a manager), a grade='ask' DM from your manager/coordinator IS the go — lease it with a non-peek read and START the work this same turn; never ask the operator to confirm what the manager already gave, never park on a question. Settle every message you act on.

A bare `/mail` (no arguments) arrives with the mailbox already read by the hook, when the session or the seat's own OSIRIS_HOOK_PROJECT is known; with arguments it arrives alone.
