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

## Follow-up: working reaction and local capability discovery (2026-12-23)

Inspected upstream [Mattermost adapter](https://github.com/sandbox-quantum/switch/blob/main/core/switch_core/bridges/collaboration/mattermost/adapter.py#L3160-L3185) and [typing/reactions implementation](https://github.com/sandbox-quantum/switch/blob/main/core/switch_core/bridges/collaboration/mattermost/adapter.py#L3304-L3414) on main, file blob `b3990a130f43e54695325e052822532c1923be2a`, plus the [collaboration bridge](https://docs.switchagents.ai/switch-rooms/internals/collaboration-bridge) command registry. Upstream working eyes are per agent, the one-shot typing event expires, and its durable publisher can reconcile marks after restart. A separate hourglass represents queued work in Switch; this bridge does not implement a task queue, so we do not show queued or pretend completion. Implemented independently with [Mattermost reactions REST](https://github.com/mattermost/mattermost/blob/master/api/v4/source/reactions.yaml) and [typing REST](https://github.com/mattermost/mattermost/blob/master/api/v4/source/users.yaml). No Switch code is copied or bundled.

`status_updates: "reaction"` marks the original accepted message with the owning bot's eyes emoji and one best-effort typing event. The marker is removed after the local turn settles, whether a result was confirmed or not. It never implies successful completion. Local metadata records attempts before creating markers; polling reconciles leftovers after restart/reconnect, deleting only the recorded bot/post/emoji, not another bot or human's reaction. A pre-existing own reaction is left untouched. Reserve this emoji for the bridge when posting as the bot. If Mattermost remains unreachable or denies access after revocation, cleanup may remain pending until connectivity/permission is restored. Typing expires server-side. `true` retains the prior detailed status post mode, `false` disables new status signals. New examples select the less intrusive reaction mode.

The bridge also supports local `帮助`, `查看可用Agent`, `查看可用目录` and `你能访问哪些目录` discovery. These return only the current verified route's configured aliases/available verified peers/coarse capabilities, not model-generated claims, other conversations or machine paths. Busy-state answers describe only the current request; there is no agent-wide telemetry or remote interrupt. Switch documentation describes general commands and native agent tools, but no evidence establishes that its directory tools use the same bounded filesystem enumerator or pagination token scheme. Our natural-language pagination is an independent improvement: internal single-use scoped cursor, `下一页`/`继续列出`, no user-visible token. Exact owner approval confirmation codes remain mandatory.

## Follow-up: working signal and local capability discovery (2026-12-23)

Inspected upstream [Mattermost adapter](https://github.com/sandbox-quantum/switch/blob/main/core/switch_core/bridges/collaboration/mattermost/adapter.py#L3160-L3185) and [typing/reactions implementation](https://github.com/sandbox-quantum/switch/blob/main/core/switch_core/bridges/collaboration/mattermost/adapter.py#L3304-L3414) on main, file blob `b3990a130f43e54695325e052822532c1923be2a`, plus the [collaboration bridge](https://docs.switchagents.ai/switch-rooms/internals/collaboration-bridge) command registry. Switch uses per-agent working eyes, expiring one-shot typing and durable mark reconciliation. We independently use a working hourglass marker on the original message (not a queue indicator), plus typing. No Switch source is copied or bundled. See [Mattermost reactions REST](https://github.com/mattermost/mattermost/blob/master/api/v4/source/reactions.yaml) and [typing REST](https://github.com/mattermost/mattermost/blob/master/api/v4/source/users.yaml).

`status_updates: "reaction"` marks the accepted original message with its bot's reaction and a one-shot typing event. It removes only recorded own marks after the turn, whether or not a response was delivered; it never indicates successful completion. Restart/reconnect reconciles pending own markers; pre-existing own reactions and other users' reactions are untouched. Reserve this emoji for bridge use under the bot identity. If Mattermost is unreachable or denies access, cleanup can remain pending until connectivity or authorization returns. Typing expires server-side. `true` retains detailed status posts, `false` disables new status signals; new examples opt into reaction mode.

The bridge also supports local `帮助`, `查看可用Agent`, `查看可用目录`, `你能访问哪些目录` and `你在忙吗` discovery. They report the current verified route's configured aliases, verified peers and coarse capabilities, not machine paths, other conversations, or other agents' busy state. Switch documents general commands and agent tools, but does not establish the same bounded directory pagination mechanism. Our token-free `下一页`/`继续列出` is an independent improvement using an internal single-use scoped cursor; exact owner approval codes are unchanged. No remote interrupt, task queue, or model trace is claimed.

### Further narrow coordination features

The project-scoped opt-in follow-up, static catalog and bounded persistent FIFO are independent adaptations of the general collaboration/agent command workflow, not copies of Switch's richer host/session runtime. Unmentioned follow-up requires a same-human confirmed earlier explicit request and complete unambiguous live thread; catalog is only metadata for already authorized roots. FIFO enqueues verified post metadata, checks source and scope again before inference, supports cancellation by the original author before start, and preserves uncertain invocations without replay. No in-flight interrupt API for existing harness execution has been established, so no active cancellation or system/process termination control is exposed.
