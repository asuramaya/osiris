Tell the reader what is in the mailbox. If its text came with the prompt, answer from that and call nothing. Otherwise call the osiris MCP tool `inbox` with peek=true, render='text' (mount with cwd + $CLAUDE_JOB_DIR if not mounted).

ANSWER in plain words, short: first what needs an answer (who asks, what for, since when), then the rest in a line or two by sender. Say what you already dealt with. Give a message's number only where it is needed.

A peek leases nothing. SETTLE each message you act on: send(reply_to=<id>) or inbox(ack=[ids]).

WHOSE TAB DECIDES WHO SAYS GO: in the OPERATOR's own tab, act only at the operator's word. In a WORKER's tab (you hold a seat with a manager), a grade='ask' DM from your manager/coordinator IS the go: lease it with a non-peek read and START this same turn; never ask the operator to confirm it, never park on a question.

A bare `/mail` arrives with the mailbox already read by the hook; with arguments it arrives alone.
