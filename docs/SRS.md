# AI Engineering Task Server SRS

December 28, 2026 · @Mark

## 1. Purpose and Scope

This server manages the status, to-dos, and approvals of multiple projects in one place, and delegates engineering work to AI agents. People decide when work starts and whether it is approved, and every change leaves evidence.

The first environment of use is personal projects. There is one user, and the server runs on that user's own Mac. Every record carries an owner ID so that use can later be extended to a team.

**In scope**

- An overall status view that collects the progress, to-dos, and pending approvals of all registered projects
- An API that external devices such as an ESP32 use for queries and commands
- Task creation, planning, development, verification, approval, and deployment targeting GitHub repositories
- A Kanban board UI in which tasks move between stages, split, and merge
- Development in isolated sandboxes and A/B comparison tests
- A second process template, **media production** (short-video generation pipeline), run by trusted server-side workers (Section 5, Media Production Process)
- Accumulation of work history and extraction of golden case candidates (team sharing comes in stage 4)
- An MCP interface through which agents communicate with the server

**Out of scope**

- Firmware and screen layout for the ESP32 device (separate repository)
- Sign-off by superiors or multi-level approval
- Code repositories other than GitHub
- Production A/B testing that splits real user traffic

## 2. Terms and Roles

The person who creates a task is its owner, and the owner is also the one who starts and approves it.

| Term | Definition |
| --- | --- |
| Task | A unit of work created by a person. It has requirements, a process, and an owner |
| Process | The order of stages a task goes through. It is specified when the task is created |
| Gate | A point that can be passed only with a person's decision |
| Evidence | Execution records and outputs collected directly by the server |
| Golden case | An exemplary work case that a person has confirmed as worth reusing in later work |
| Comparison test | A test that measures and compares the performance or system behavior of option A and option B under the same conditions |

| Role | Can | Cannot |
| --- | --- | --- |
| Owner | Create, start, approve, reject, and stop tasks; confirm golden cases | Approve another person's task |
| Team member | View the board and evidence; use shared golden cases | Start or approve another person's task |
| Agent | Ask questions, submit plans, develop inside the sandbox, submit results | Start, approve, deploy, or view credentials |
| Administrator | Connect repositories; configure process templates and retention periods | Modify evidence or approve on someone's behalf |

In the personal-use stage, one person is both owner and administrator. The team member role is added in stage 4.

## 3. Task Flow and Kanban Board

The board's columns are the process stages, and the cards are tasks. A card moves to the next column past the start instruction and approval only when the owner decides.

![Diagram: A person decides the start and the approval, and between them the task splits and merges (task flow; the two highlighted points are human decisions)](images/chart-0535f5c9c02748e1.png)

*The text below describes the image above and may be incomplete or inexact.*

+ Task registration
+ Requirements check
+ Planning
+ Review
+ Start instruction (highlighted)
+ Subtask A
+ Subtask B
+ Compare / merge
+ CI
+ Approval (highlighted)
+ Deployment
+ Task registration → Requirements check
+ Requirements check → Planning
+ Planning → Review
+ Review → Start instruction
+ Requirements check → Task registration: insufficient information
+ Compare / merge → CI
+ CI → Approval
+ Approval → Deployment
+ Compare / merge ← Subtask A, Subtask B
+ Subtask B ← CI, Approval: redevelop on CI failure or rejection
+ Start instruction → Subtask A, Subtask B: branch after creating sandboxes

**Board behavior rules**

- **Movement:** The server moves a card when the stage conditions are met. The same condition checks apply when a person drags the card.
- **Branching:** One parent card splits into several subcards. Each subcard has its own branch and sandbox.
- **Work-split merge:** When all subcards are finished, they are merged into the parent branch. If there is a conflict, the parent card is stopped and the owner is notified.
- **Comparison merge:** The measurement results of options A and B are shown, and only the option the owner chooses is merged. Evidence for the option not chosen is also preserved.
- **Post-merge verification:** CI does not reuse subcard results; it runs again on the merged code.
- **Display:** A card shows the owner, current stage, reason for waiting, elapsed time, cost, and subcard progress.

## 4. System Architecture and Trust Boundaries

The server is the core, and MCP is the channel through which agents talk to the server. What an agent says is not trusted; the server verifies it.

![Diagram: An agent can reach GitHub only through the server (system architecture; the dashed line is the isolated area)](images/chart-f3e1f50f828250bb.png)

+ User · Kanban board · logs in with their own account
+ External devices · ESP32, phone, etc.
+ Task server
  + Workflow engine · enforces stage order · branching and merging, gates
  + Evidence store · append-only · tamper detection by hash
  + Knowledge base · per-developer history · golden case confirmation and registration
  + Credential broker · holds credentials · performs external actions on the agent's behalf
+ Agent inside sandbox (dashed) · no credentials, isolated per task
+ GitHub · PR, CI, deployment
+ User · Kanban board → Task server: register, start, approve
+ External devices ↔ Task server: queries, limited commands
+ Agent inside sandbox ↔ Task server: MCP: submit plans and results, query knowledge
+ Task server → GitHub: short-lived token

- **Functions exposed through MCP:** query tasks, post questions, submit plans, propose subtasks, submit results, query knowledge
- **Functions not exposed through MCP:** start, approve, confirm golden cases, deploy, modify evidence
- **PR author:** A GitHub App creates the PR. GitHub does not let a PR author approve their own PR, so if the owner were the author, the owner's approval would be blocked.

### What to Build and What to Reuse

The board and execution environment are trialed with the open-source [Kandev](https://github.com/kdlbs/kandev), while evidence, golden cases, and comparison tests are built in-house.

| Component | Approach | Reason |
| --- | --- | --- |
| Kanban board, subtasks | Kandev | Provides board and subtask features |
| Sandbox | Kandev's Docker execution | Provides container isolation. Local process execution is not isolation, so it is not used |
| PR integration | Kandev | Provides GitHub PR creation and linking |
| Start and approval gates | Decide after trialing Kandev | Must check whether an agent can pass the gates through MCP |
| Credential broker | Build in-house | The key control that keeps agents from seeing credentials |
| Evidence store | Build in-house | The Kandev introduction page shows no audit log feature |
| Knowledge base, golden cases | Build in-house | Requires a flow in which a person confirms registration and application |
| Comparison test | Build in-house | The Kandev introduction page shows no A/B comparison feature |
| Remote relay and phone web screen | Build in-house, hosted on Vercel | Lets a phone see status and send orders without opening a port on the Mac. See Remote Access |

Kandev is licensed under AGPL-3.0. The parts built in-house are kept as a separate server without modifying Kandev code, and license obligations are checked before offering it as a service to others.

The overall status view, project list, and device API are also built in-house. That way, devices and the project list can still be used as they are even if Kandev is replaced with another tool.

## 5. Functional Requirements

The number in the Stage column refers to the release stages in Section 8.

### Tasks and Processes

| ID | Requirement | Stage |
| --- | --- | --- |
| FR-01 | The owner creates a task by entering a title, goal, target repository, and completion criteria | 1 |
| FR-02 | A process template can be chosen for each task, and stages can be added or removed. The start instruction and approval cannot be removed | 1 |
| FR-03 | The agent checks whether the goal, scope, completion criteria, and test method are sufficient, and posts questions if they are not | 1 |
| FR-04 | In a read-only state, the agent submits a plan covering what will change, how, the risks, and the test plan | 1 |
| FR-05 | A start instruction is bound to a specific plan version. If the plan changes afterward, a new instruction is required | 1 |
| FR-06 | The owner can stop a task at any time, and stopping it also stops its sandbox | 1 |

### Development and Branching

| ID | Requirement | Stage |
| --- | --- | --- |
| FR-07 | After the start instruction, a sandbox and branch dedicated to the task are created | 1 |
| FR-08 | The sandbox's external communication is restricted to an allowlist | 1 |
| FR-09 | The agent proposes splitting into subtasks, and the owner confirms this during plan review | 2 |
| FR-10 | Subtasks run in parallel, and all must finish before moving to the merge stage | 2 |

### Comparison Tests

| ID | Requirement | Stage |
| --- | --- | --- |
| FR-11 | Metrics, load conditions, repetition count, and pass criteria are fixed in the plan before execution | 2 |
| FR-12 | Options A and B run with the same resources, the same data, and the same conditions | 2 |
| FR-13 | Variation between repeated runs is shown along with the average, and a difference within that variation is marked "no difference" | 2 |
| FR-14 | The owner decides which option to adopt | 2 |

### Verification, Approval, and Deployment

| ID | Requirement | Stage |
| --- | --- | --- |
| FR-15 | Results are turned into a PR, and the server fetches the GitHub Actions CI results directly | 1 |
| FR-16 | The approval screen shows the changes, test results, deviations from the plan, and evidence in one place | 1 |
| FR-17 | An approval is bound to a specific commit hash. If further commits are added, the approval becomes invalid | 1 |
| FR-18 | A rejection records the reason, and the card returns to the development stage | 1 |
| FR-19 | Only approved commits are deployed, and the deployment result and rollback method are recorded | 3 |

### Agent Work Verification

Work done by an agent is checked before the owner accepts it. This is an aid to the owner's approval (FR-16), not a replacement for it.

| ID | Requirement | Stage |
| --- | --- | --- |
| FR-60 | For a project's uncommitted and unpushed changes, a reviewer agent that did not write them reviews the diff in a read-only mode and gives a verdict of pass or changes needed. The diff is treated as data (NFR-05) | 1 |
| FR-61 | QA runs the project's test command. The server runs it and records the exit code and output itself. The command is set by the owner in the project list, never by an agent or the web page | 1 |
| FR-62 | A check passes only if the tests pass and the review passes on the same code. If the code changes, the result is marked outdated (as in FR-17) | 1 |
| FR-63 | A review that could not see the whole change (too large, or files withheld as possible secrets) cannot pass | 1 |
| FR-64 | Findings can be sent back to the writing agent for fixing, only when the owner chooses to (FR-18) | 1 |
| FR-65 | Every agent that changes files writes evidence: specific claims, how to check each one, and what it did not check (`work-evidence` skill). Without current evidence the work cannot pass | 1 |
| FR-66 | The verifier shares no context with the writer: a new process in an empty folder, without memory, project instructions or tools, given only the owner's goal, the changes, the evidence and the server's test output | 1 |
| FR-67 | The result says who acts next: pass; redo by the agent (tests failed); or a person (cannot be checked, or the tests and verifier disagree). It does not depend on an agent judging whether something is unclear | 1 |

Until sandboxes exist (NFR-03), QA runs the changed code directly on the owner's Mac. It therefore starts only when the owner asks.

### Knowledge Base and Golden Cases

| ID | Requirement | Stage |
| --- | --- | --- |
| FR-20 | Requirements, plans, results, and reasons of completed or rejected tasks are accumulated per developer | 1 |
| FR-21 | Secrets and personal information are detected and removed before saving | 1 |
| FR-22 | Golden case candidates are extracted from tasks that passed CI and were approved, and shown with the grounds for selection | 3 |
| FR-23 | **Registration confirmation:** Only candidates confirmed by the owner of the work are registered as golden cases. Team sharing is added in stage 4 | 3 |
| FR-24 | **Application confirmation:** When a golden case that fits a new task is found, it is suggested with its source, and is reflected in the plan only after the new task's owner confirms it | 3 |
| FR-25 | Golden cases are versioned, and those derived from work that was later reverted are marked for re-confirmation | 3 |

### Overall Management

The structure of project repositories is not changed. The project list is kept in a single `projects.yaml` file in a private management repository, and all other state is read from GitHub.

| ID | Requirement | Stage |
| --- | --- | --- |
| FR-26 | `projects.yaml` records each project's name, repository, purpose, status, priority, next to-do, default process, and optional local folder path. The path stays on the Mac (FR-50) | 0 |
| FR-27 | Issues, PRs, CI results, and recent commits are fetched read-only from GitHub; people do not record them separately | 0 |
| FR-28 | Items from all projects are collected into three lists, **In progress, To do, and Pending approval**, and sorted by priority | 0 |
| FR-29 | Project status is one of active, on hold, or closed. There is a limit on the number of simultaneously active projects (default 3), and if it is exceeded, the user is asked to put one on hold | 0 |
| FR-30 | Each project shows the date of its last activity. A project with none for a certain period is marked in the data, without an alert | 0 |
| FR-31 | Dependencies between projects are recorded, and items blocked by preceding work are marked | 2 |

### External Device Integration

The server does not know the type of device. An ESP32, a phone, and a desktop widget use the same API.

| ID | Requirement | Stage |
| --- | --- | --- |
| FR-32 | The device API is versioned and consists of these operations: summary, project list, tasks of a project, approvals needed, task detail, and command | 0 |
| FR-33 | The summary contains the number of projects, the counts of the three lists across all projects, and the top approvals needed. A short title is provided separately to fit small screens | 0 |
| FR-59 | A device receives three kinds of information. **(1) Projects:** the current project list, each with its status and the counts of the three lists. **(2) Tasks:** the tasks that came up in a project and the current state of each. **(3) Approvals:** every item that waits for a person's decision, which means a start instruction as well as an approval, with the kind of decision and the command that makes it, what is being decided, the version the approval would be bound to, the estimated cost, and whether this device is allowed to approve it | 0 |
| FR-34 | A device is registered with a one-time code issued from the web screen. Each device uses a separate token that can be revoked at any time | 0 |
| FR-35 | Responses include the update time. If the device cannot connect to the server, it can indicate that the last state is out of date | 0 |
| FR-36 | Priority change, hold, stop, and resume can be commanded from a device | 1 |
| FR-37 | A device that goes through personal login and biometric authentication and can show the changes, such as an Android phone, can start and approve just like the web. A device without identity verification, such as an ESP32, can approve only work that changes only documentation or tests, has passed CI, and involves no deployment | 1 |
| FR-38 | A command includes a unique number, expiry time, and target commit hash. Commands whose target has changed or that have already been processed are rejected | 1 |
| FR-39 | For commands from a device, both the owner ID and device ID are recorded in the evidence | 1 |

A device token proves only which device a command came from, not who pressed the button. For this reason, the approval scope of devices without identity verification is limited by FR-37. Android starts with the web screen opened in the phone browser, and an app is built when notifications or widgets become necessary. Remote access from outside the home network goes through the relay described in Remote Access.

### Media Production Process

The task server also manages non-code work. The first case is a short-video production pipeline: an **episode** is a task, and the same board, gates, evidence, and device API apply. A prototype of the pipeline lives in this repository under `workers/media/` (`produce.py` runs the stages and `produce_daemon.py` serves the device API), and it follows this section.

| Stage | Worker | Automatic or gate | Output checked by the server |
| --- | --- | --- | --- |
| Frames | Image generation in the owner's logged-in browser session | Automatic | Each frame is 9:16, at least 720 px wide, and not a duplicate of another frame |
| Frame review | None | **Gate (person decides)** | Approval is bound to the exact set of frames |
| Clips | Video generation in the owner's logged-in browser session | Automatic, spends credits | Each clip exists and is about 4 seconds long |
| Render | Local voice, subtitle, sound effect, and merge tools | Automatic | Final files exist for every language and loudness is within the target |

Because the Clips stage spends credits, the frame-review approval is also the credit-spending approval.

| ID | Requirement | Stage |
| --- | --- | --- |
| FR-40 | A `media-production` process template exists with the stages above. Frame review cannot be removed, and the Clips stage cannot start without it | 1 |
| FR-41 | The frame-review approval is bound to a version identifier of the frame set. If any frame changes afterward, the approval becomes invalid, as in FR-17 | 1 |
| FR-42 | Before approval, the screen shows the estimated credits for the remaining clips. A task has a credit limit, and when it is reached the task stops (NFR-07) | 1 |
| FR-43 | Each automatic step is tried at most 3 times, with a longer wait before each retry. After the third failure the task stops and shows the reason and the failed cut | 1 |
| FR-44 | Errors that waiting cannot fix, such as exhausted credits or a usage limit, are not retried. The task stops at once and shows the reason | 1 |
| FR-45 | A step counts as finished only if the server's own check of its output passes. Success reported by the worker or the web service is not enough | 1 |
| FR-46 | Running the task again resumes from the last finished cut. A generation that has already started is picked up, and credits are not spent twice for the same cut | 1 |
| FR-47 | Anything the pipeline creates in an external service, such as a chat or project, is recorded by its identifier, and only those items are deleted after use. Items created by other means are never deleted | 1 |

**Staged tasks and coding rules.**

| ID | Requirement | Stage |
| --- | --- | --- |
| FR-71 | A task moves through Backlog, Curating, Planning, Executing, AI Verify, Review, QA Verify, Deploying, Done. Only the server moves it | 1 |
| FR-72 | Coding rules are checked by the server or given to the agents as guidance. Rule files are outside the project folder | 1 |
| FR-73 | A person approves the start (the plan as read) and reviews the result (the changes as verified). Changed files cancel a review approval | 1 |
| FR-74 | A failed check returns the task to the writer, at most 3 times, then a person decides | 1 |
| FR-75 | Each task is shown as a vertical timeline with the log and results of every stage | 1 |
| FR-76 | Deploying performs a configured deployment (not built: the stage records that nothing was deployed) | 2 |

**Setup for any user.** Nothing personal is in this repository.

| ID | Requirement | Stage |
| --- | --- | --- |
| FR-68 | The video project folder is chosen by the user (menu bar or command line) and saved on the Mac. Channel name, languages and character sheets come from that folder's `media.json` | 1 |
| FR-69 | An empty folder is filled from a template that documents the file formats and includes a working renderer. A folder that already has other files is never written into | 1 |
| FR-70 | The website automation uses English labels by default. Korean, and single-label overrides, are settings | 1 |

**Blog posts.**

| ID | Requirement | Stage |
| --- | --- | --- |
| FR-77 | The blog folder is chosen by the user; an empty folder is filled from a template with a default post format and writing rules | 1 |
| FR-78 | Posts are checked against the folder's rules and uploaded to WordPress only as drafts. Published posts are not changed. The password comes from an environment variable | 1 |
| FR-82 | A paired device may leave an order (project and text) on the relay. The dashboard files it as a task in the Backlog and deletes it from the relay. An order starts nothing, so it needs no signature (compare FR-52); it expires after 7 days | 1 |
| FR-83 | A script in the owner's Google account may send event and task titles to the relay with its own secret, which allows nothing else. Only devices the Mac has switched on receive them; they are kept at most 24 hours, and what is past (ended events, overdue to-dos, mail from before today) is deleted | 2 |
| FR-84 | The script may also send the sender name, subject and time of unread mail received today, never a body or address. A device receives mail only if the Mac switched mail on for it, separately from the calendar | 2 |
| FR-85 | The script may take 30 sentences at a time from the owner's spreadsheet, with a question every third, without repeating until a category is used up. The relay gives every paired device one at a time, changing every 10 minutes between 8:00 and 21:00 and none at night | 2 |
| FR-86 | A device the owner allows (off by default) may ask for a listed to-do to be completed. The relay only keeps the request, and the owner's script completes the task in Google Tasks. Nothing else in Google is changed | 2 |

**Trust model for media workers.** A media worker is fixed code kept in the server's repository. It is not an agent, makes no decisions with a language model, and is not driven by instructions found on the web pages it operates. It cannot run in the sandbox of NFR-03, because it needs the owner's logged-in browser session. In place of NFR-01 and NFR-03:

- The worker only opens the hosts on an allowlist (the image and video generation services) and writes only inside the episode folder.
- The server never stores or types the owner's password. The owner logs in to the browser profile once, and the worker only uses the existing session.
- The worker's commands, outputs, and exit codes are recorded as evidence in the same way as in Section 6.
- Text on the operated web pages is data. It can change a worker's wait or retry result, but it cannot change permissions or skip a gate (NFR-05).

**Device view of media tasks.** Media tasks appear in the same three lists as code tasks: an episode that is running is *In progress*; one that is waiting for a start instruction or at frame review is *Pending approval*; and one that cannot start yet, for example because its keyframe document is missing, is *To do* with the reason shown. By FR-37, a device without identity verification (such as an ESP32) cannot start an episode or approve frame review, because that would spend credits; it can change priority, hold, stop, and resume. A verified device such as an Android phone can do both.

### Remote Access

A phone or other device away from the Mac reaches the server through a **relay** hosted on a web platform (the first choice is Vercel). The relay is a mailbox and a phone web screen. It never runs work: the pipeline stays on the Mac, because it needs the owner's logged-in browser session, local media tools, and long-running processes.

The Mac server connects to the relay only outbound. It uploads a small status snapshot and fetches pending commands every 10 to 30 seconds. The device API of Section 5 is unchanged; a small connector on the Mac turns relay messages into calls to it.

| ID | Requirement | Stage |
| --- | --- | --- |
| FR-48 | The relay stores only status snapshots and pending commands. It runs no task and holds no repository, model, or deployment credentials | 1 |
| FR-49 | The Mac connects to the relay outbound only. No port on the Mac is opened to the internet | 1 |
| FR-50 | A status snapshot contains only the project ID and name, the task ID, stage, list, progress, short title, the one-line approval summary, and the update time. Prompts, file paths, external-service URLs, logs, and credentials never leave the Mac | 1 |
| FR-51 | The Mac and each device use separate relay credentials. The Mac can read commands and write status; a device can read status and write commands | 1 |
| FR-52 | A command that starts a task or approves a gate must carry a passkey (WebAuthn) signature made after biometric verification on the device. The Mac verifies the signature against the public key registered at pairing and rejects anything else. The relay is never trusted to vouch for who sent a command. This is what makes a phone a device with identity verification under FR-37 | 1 |
| FR-53 | A signed command contains a unique number, the item, the command, the target version, the issue time, and an expiry of at most 10 minutes. The Mac rejects duplicates, expired commands, and commands whose target has changed (FR-38) | 1 |
| FR-54 | A command is deleted from the relay once the Mac has fetched it, or when it expires | 1 |
| FR-55 | The phone shows the time of the last status it received and marks the status out of date after a set time (FR-35). An order sent while the Mac is offline expires instead of running later | 1 |
| FR-56 | Pairing uses a one-time code issued on the Mac, and the passkey is created during pairing. Revoking a device on the Mac deletes its public key and invalidates its relay credentials | 1 |
| FR-57 | Spending limits (FR-42) and the owner's other limits are enforced on the Mac, whatever the relay sends | 1 |
| FR-58 | A push notification carries no item content, for example only "approval pending" | 2 |

**What this does and does not protect against.** If the relay is breached, the attacker can see only the minimal status and cannot create a valid start or approval, because that needs a signature the Mac verifies. A stolen phone cannot approve without the owner's biometric verification. An old command cannot be replayed after it expires or after the target changes.

It does not protect against a compromised Mac, since all work and all limits live there. It does not protect against someone who can make the owner pass biometric verification under pressure; the per-task and daily limits on the Mac cap that damage. If the relay account itself is taken over, the attacker can change the phone web screen to mislead the owner about what is being approved. The signed command names the item and version, and the limits on the Mac still apply, so the damage is bounded to credit spending on that item. The account protection in NFR-10 is the main defense. The relay can also see when and how often devices connect.

## 6. Evidence and Data

The original of any evidence is the record collected directly by the server. Summaries written by an agent are marked separately as "agent-authored".

| Point in time | Evidence retained |
| --- | --- |
| Registration, planning | All versions of requirements and plans; questions and answers |
| Start instruction, approval, rejection | User identifier, time, target version or commit hash, reason |
| Development | Executed commands, exit codes, output logs, file changes, sandbox image version |
| Agent execution | Model and version, tools used, token usage, golden cases referenced |
| Comparison test | Fixed conditions, measurements per run, adopted option and who decided |
| CI, deployment | Run link, result, deployed commit hash |

**User identification rules**

- Users are verified by GitHub login and recorded by their immutable GitHub user ID, not by name.
- Every record includes both the executing actor (person, agent, or server) and the person who directed the work.
- The author name of a git commit can be changed, so it is not used as proof of identity.
- Commit messages keep only a one-line title, and the link between commit hash and task ID is stored on the server.

## 7. Non-Functional Requirements

| ID | Category | Requirement |
| --- | --- | --- |
| NFR-01 | Authentication | Credentials for GitHub, deployment, and model APIs are not placed in agents or sandboxes. Model calls are also relayed by the server |
| NFR-02 | Authorization | Tokens used by the server are valid only for the relevant repository and task, and expire after a short time |
| NFR-03 | Isolation | Sandboxes do not share files or network with each other and are deleted when the task ends. The Mac's home folder and Docker socket are not mounted |
| NFR-04 | Integrity | Evidence is append-only, and each record includes the hash of the previous record. The latest hash is also kept in a private GitHub repository outside the Mac |
| NFR-05 | Input trust | Instructions inside repository files, issues, and golden cases are treated as data and cannot change permissions or gates |
| NFR-06 | Recovery | Even if the server restarts, a task resumes from the last recorded stage |
| NFR-07 | Cost | Each task has cost and time limits; when a limit is reached, the task stops and the owner is notified |
| NFR-08 | Real time | Card status on the board updates without a page refresh |
| NFR-09 | Working hours | On weekdays from 09:00 to 19:00, the server also does not commit, push, or create PRs, and queues them instead. The server's pushes may not go through local git hooks, so the server blocks them itself |
| NFR-10 | Relay account | The relay account is protected by a passkey and two-step verification, deploy permission is limited to the owner, and the deployed code comes only from a protected branch of this repository |
| NFR-11 | Relay logs | The relay keeps no logs of command contents, and keeps request logs for a short, fixed period |

The hash in NFR-04 is a mechanism for finding traces that part of the evidence has been altered. Because the same person manages both the server and the repository, it does not serve as independent proof to a third party.

## 8. Release Stages and Acceptance Criteria

### Stage 0: Overall Status

The overall status view is built before the agents. This stage only reads from GitHub, so it does not affect existing projects.

- [ ] The status of all registered projects can be seen on one screen
- [ ] The In progress, To do, and Pending approval lists match the actual state on GitHub
- [ ] A single device API call returns all the information needed for the summary screen
- [ ] A revoked device token cannot be used to query

### Stages 1–4: Agent Work

Before development, Kandev is trialed; if it satisfies all four of the following, the system is built on top of it. Any part that fails is built in-house.

- [ ] An agent cannot pass the start or approval gate through MCP
- [ ] Work can be done in a Docker sandbox without placing GitHub credentials in it
- [ ] Executed commands and raw output can be sent to an external server
- [ ] An external server is called when the stage changes, and its response can block progress

1. **Basic flow:** For one repository, everything from task registration to approval works end to end. History accumulation starts here.
2. **Branching and comparison:** Add subtask branching and merging, and A/B comparison tests.
3. **Golden cases and deployment:** Add candidate extraction, registration confirmation, application confirmation, and deployment.
4. **Team use:** Add the team member role, golden case sharing, and blocking of approvals on other people's tasks.

**Stage 1 acceptance criteria**

- [ ] No sandbox is created without the owner's start instruction
- [ ] If an agent attempts to approve or skip a stage through MCP, it is rejected and the attempt is recorded
- [ ] Start and approval records contain the GitHub user ID of the logged-in person
- [ ] Adding a commit after approval invalidates the approval
- [ ] No credentials are found in the sandbox's environment variables, files, or logs
- [ ] Altering a single piece of evidence causes verification to reveal the tampering
- [ ] From one task's evidence alone, it is possible to reconstruct who instructed and approved what, and when

## 9. Open Decisions

Stage 0 can start once item 1 is decided, and item 2 only needs to be decided before the Kandev trial.

| No. | Question | Assumption in this document |
| --- | --- | --- |
| 1 | Which projects should be registered in the overall status view, and which of them are to be worked on now? | Register all of them, with at most 3 active. Agent work is applied first to one of those that has CI and tests |
| 2 | For model authentication, which is used: subscription login or API key? | The server relays an API key. For subscription login, the trial checks whether login information is needed inside the sandbox |
| 3 | Which agent is supported first? | Claude Code is supported first, and agy is connected next |
| 4 | Does the weekday 09:00–19:00 commit restriction also apply to this server? | Yes. Planning and review can still be done during these hours |
| 5 | What is the cost limit per task? | Undecided |
| 6 | What is the deployment target? | An environment deployable with GitHub Actions |
| 7 | How long is evidence retained? | Undecided. Nothing is deleted until it is decided |
| 8 | What is the credit limit per episode, and who may raise it? | Undecided. The prototype only shows an estimate (12 credits per 4-second clip) and stops when the service reports no credits |
| 9 | Where do the media workers live? | Decided: in this repository under `workers/media/`. A separate device repository keeps only the device code (ESP32 firmware and the Android app) |
| 10 | Which store and limits does the relay use on Vercel, and what are the current plan limits for function time and storage? | Undecided. Check the current Vercel plan terms and limits before deployment. The relay needs only a small key-value store |
| 11 | How does the Mac verify WebAuthn signatures? | Undecided. Use an existing, maintained WebAuthn verification library rather than writing the verification in-house |
