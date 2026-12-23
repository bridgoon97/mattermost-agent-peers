# Switch-inspired transport hardening

Independent implementation for the Windows/WSL Python bridge. No Switch source
code, desktop client, telemetry endpoint, cloud connector or new dependency is
bundled.

## Design references

- [Switch 0.33.2 release](https://github.com/sandbox-quantum/switch/releases/tag/switch-v0.33.2);
  [collaboration bridge](https://docs.switchagents.ai/switch-rooms/internals/collaboration-bridge):
  platform post correlation, exact thread addressing, outbound connections,
  verified identities.
- [Life of a message](https://docs.switchagents.ai/switch-rooms/internals/life-of-a-message):
  ordered message cursors and separate delivery from authorization to act.
  We keep Mattermost REST polling rather than importing their server/WebSocket
  architecture.
- [Shared responsibility](https://docs.switchagents.ai/switch-rooms/resources/shared-responsibility):
  room addressing is not OS tool/file isolation. Preserve existing owner-only
  permissions and route-scoped repository roots.
- [Console 0.42.0 telemetry](https://github.com/sandbox-quantum/switch/blob/switch-console-v0.42.0/docs/TELEMETRY.md):
  packaged telemetry can start before opt-out. Do not include the updater,
  telemetry, cloud sign-in or support-reporting code.
- [Mattermost channel-post API specification](https://github.com/mattermost/mattermost/blob/master/api/v4/source/posts.yaml):
  the former since query does not guarantee contiguous posts. Its ordered page
  and before cursor semantics inform our independently written scan.

## Operational changes

* Read the newest ordered page and move backward by the oldest verified post
  ID. Up to ten pages of sixty posts per poll. Only process once the bounded
  window is complete; reject foreign/missing ordered rows, malformed order,
  repeated anchors and implausible timestamps without cursor advancement.
  Incidental context rows never dispatch. A short overlap tolerates modest
  host clock differences; synchronize clocks. History before process startup
  remains evidence only: offline work is never replayed on startup. Oversized
  backlog needs operator recovery and a fresh user request.
* Each reply, approval notice, consultation seed and final consultation result
  has a local metadata-only receipt. Commit attempted-send state before the
  POST, then mark confirmed only if the server returns a new post ID with
  exact bot author, channel and root. Retain attempts across restart. A network
  error might occur **after** the server accepted the post, so an ambiguous
  attempt is never sent again automatically. This is at-most-once intent,
  not exactly-once delivery: inspect Mattermost before a human resubmits.
* Strict recipient verification applies to all ordinary private-project
  responses, not just file reads. The actual audience must be a subset of the
  configured human IDs, bot peer IDs and the bot's own ID. Recheck participants
  and posts before releasing an answer, and target only present, verified peers.
  A membership race between the last check and a server write remains possible;
  Mattermost ACL and administrator policy are the final boundary.
* Legacy private owner DMs require an active human and revalidate the exact
  original post before source use and reply. Edits/deletions do not execute.
  Existing unified owner and native tool permissions remain intact.
* Repeated poll/validation errors back off to thirty seconds, resetting to
  three seconds upon success. Only exception type is printed locally.

## Local troubleshooting

A new additive table in each existing private SQLite route database contains
event/post IDs, channel/root IDs, purpose, attempt and confirmation timestamps.
No prompt, response text, file names or credentials are saved in this table.
Inspect only as the owning user after stopping the worker; for example:

~~~sql
SELECT purpose, attempted, confirmed,
       CASE WHEN posted_id IS NULL THEN 'unconfirmed' ELSE 'confirmed' END AS state
FROM delivery_receipts ORDER BY attempted DESC LIMIT 20;
~~~

Never post the database to a shared channel, and don't delete it to force
replay. Stop the old worker, back up its private state, run --check and start
one worker per route. The old code is not removed, and the new table does not
require a separate database service.

This patch makes no claim to prevent egress by Windows, WSL, a configured
model/agent provider or other programs on the same host. Use an approved
intranet Mattermost HTTPS endpoint (or numeric loopback in labs), independent
restricted runtimes and company-approved outbound filtering; keep internal
model access and credentials local. No data is sent to Switch by this bridge.

## Optional lifecycle visibility

The Switch-style working indicator motivated an independently implemented
Mattermost-only status post. No UI or streaming implementation was copied.
See the [Mattermost posts API](https://github.com/mattermost/mattermost/blob/master/api/v4/source/posts.yaml)
for the `PUT /posts/{post_id}/patch` operation, and [UNIFIED.md](UNIFIED.md#optional-visible-request-status)
for configuration, state meanings, and failure limitations. Status is based on
local observed lifecycle and verified server receipts; it never relays model
reasoning, traces, percentages, paths or prompts.
