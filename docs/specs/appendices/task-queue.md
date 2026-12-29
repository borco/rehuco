# Task Queue — Serial Work, Cooperative Stops, and Lifetime

[[[appendices.task-queue]]]

## Overview

[[[appendices.task-queue#overview]]]

- [#201: feat: task queue engine — serialized background jobs with pause/resume/cancel/reorder](https://github.com/borco/rehuco/issues/201)
- [#237: feat: per-job pause via a job cursor — plus explicit removal and retry](https://github.com/borco/rehuco/issues/237)
- [#238: feat: queue persistence — a job registry, serializable jobs, and validation on start](https://github.com/borco/rehuco/issues/238)
- [#202: feat: task queue dock — the visible queue, its context menu, and per-job controls](https://github.com/borco/rehuco/issues/202)

How slow work gets off the interactive path: checksum runs, directory scans, copies, bulk conversions,
and every save ([[sync#apply-payload]], [[nodes#readiness-per-op]]). The component itself is named in
[[architecture-design#components]]; this page covers the engine in `rehuco_core/tasks/`, the agent's
queue file over it, and now the dock that shows both (§8) — and the decisions behind all three.

The one sentence the whole design falls out of is the component's own: *"multi-selecting serializes the
work rather than running it all at once."*

## 1. It lives in `rehuco-core`, and knows nothing about Qt

[[[appendices.task-queue#home]]]

`borco-pyside` was the obvious alternative — the logging stack lives there, and a queue is the same
*kind* of thing. Three reasons it is here instead:

- **The queue's contract is written in rehuco's own specification.** A component described in
  [[architecture-design#components]], scheduled in [[implementation-plan]], and referred to by name from
  five other specs is not generic infrastructure that happens to be useful here. `borco-core` acquired
  its guest status by being given rehuco's code early, and [[packaging-deployment#three-packages]] says
  plainly that nothing rehuco should assume the `borco-*` packages stay in this repo.
- **The node runs jobs too.** [[architecture-design#components]] gives the node the long jobs and the web pages —
  headless, a child of the agent with no display of its own ([[nodes#node-status]]). A Qt-based engine could never be
  one of its pieces, and [[packaging-deployment#three-packages]] rejected extras precisely so that "the node has no GUI
  dependencies" stays structural rather than carefully-maintained.
- **It is what makes the engine testable.** Concurrency is the whole risk here; being able to test
  ordering, pausing, cancelation and teardown with no `QApplication` and no event loop is worth more
  than the one adapter class the split costs.

### 1.1 What an observer is told

[[[appendices.task-queue#observation]]]

**A GUI observer is the piece that buffers and marshals**, exactly as the log bridge does for records
([[appendices.logging#batching]]). The engine deliberately does none of it: it calls its listeners
synchronously, on whichever thread the change happened on, the same contract `logging` gives a handler.
A queue in front of a queue would be one more place for records — and rows — to be lost.

**A running job's own checkpoint is told only to whoever keeps the queue on disk** (#736): a listener that is also a
`PersistingTaskQueueListener` hears `job_captured`, a second protocol beside the five calls rather than a sixth, since
a capture changes nothing a row shows (§6.1). It answers whether the queue is now on disk, and the engine hands that
answer back to the job: a listener that says no, or fails while being told, counts as *not written*.

> [!NOTE]
> This means a job hashing a large tree calls `job_updated` once per file, on the worker thread. The
> coalescing that turns that into one repaint belongs to the observer, which is the only layer that
> knows what a repaint costs. The engine reporting less would be the engine deciding for it.

## 2. Serial per chain, by construction, not by configuration

[[[appendices.task-queue#serial]]]

- [#563: feat(core): task queue runs one job per chain, chains in parallel](https://github.com/borco/rehuco/issues/563)

One job in flight **per chain**, and **no number to raise**. Ten checksum jobs against one disk are slower run
together than run in turn, so serialization is the specified behavior rather than a starting value — and a
`maxConcurrency` setting would be an invitation to break it.

**A chain names the resource its jobs would hammer.** Every job declares one (`TaskJob.chain`), read once at enqueue:
jobs sharing a chain run one after another, in the queue's order; jobs in different chains run at the same time;
`None` is unchained and runs as soon as it is accepted. Every job that has not thought about it inherits
`DISK_CHAIN`, *this machine's disks*, so the hashes, scans and conversions take turns exactly as they did when the
queue had one line; a record's image scan (#323, [[reference-images#scan-sidecar]]) is among them, being mostly reading. A save knows its server and declares it, so it lands beside a thousand-file sweep instead of
behind it, and two saves to one share still take turns. `LIBRARY_CHAIN` is the store libraries': every library scan
and every rebalance of a root's buckets takes turns on it, so the two never move one tree at once
([[mounts-and-storage#bucket-rebalance]], #681).

**A chain name is claimed, not spelled.** A string can be spelled alike by two authors who never met: a checksum job
and a save both calling theirs `nas` would take turns nobody asked for, and a typo would put a job in a chain of its
own and run it beside the work it was meant to wait for. So a job module registers a **family** once, at import, in
`DEFAULT_CHAIN_REGISTRY` — a second claim of the same name raises — and builds its keys only through it: the name
alone, or `name:resource` for one chain per resource. A name never holds the `:`, so the part of a key before its
first `:` names exactly one family and two families' keys cannot be equal. The queue refuses a job whose chain no
family owns, and drops one restored from a queue file whose family this build no longer registers, as it drops an
unknown kind (§6.3).

This is the answer to the question this section used to record as *no, for now*: whether a parallel lane is ever
allowed. It said a lane over a different resource would be **a second queue, never a count on this one**, because a
queue with a number makes the protected resource invisible. A chain keeps that property — each one names its
resource — and generalizes the second queue to a key **the job owns**, because the job is what knows which resource
it would hammer. One queue still holds every row, so the dock, persistence, reordering and the exit sequence are
unchanged.

**One daemon thread per chain with work**, started when the chain first has a queued job and gone once it has been
idle for a couple of seconds; an unchained job gets a thread of its own. Pausing, canceling, removing and moving act
on one entry whatever its chain, and `paused` is still derived from the rows. Shutdown stops every worker and joins
them against one shared deadline, so quitting does not take longer because more chains were busy.

`QThreadPool` was considered and rejected on three counts: serial would become a setting; a submitted `QRunnable` is
no longer the queue's to reorder, so the pending list would have to be kept outside the pool anyway; and the global
pool is shared with other background work and joined by Qt at exit, which a job blocked on a switched-off server
would hold up ([[appendices.code-conventions#worker-threads]]). A `QThread` with a worker object moved onto it was
rejected for forcing jobs to be `QObject`s, which contradicts *the engine knows none of them*.

## 3. The engine schedules; the job stops itself

[[[appendices.task-queue#jobs]]]

A job is a `Protocol`. The engine orders jobs, runs one at a time per chain (§2), and records outcomes; **everything
about stopping belongs to the job**. Asking a running job to pause or cancel is a call *into* it —
`pause()`, `cancel()`, `resume()` — and it holds the request and acts on it wherever its own work
divides.

**Stopping is cooperative, because the alternative is unsafe.** A thread cannot be killed: a job
halfway through a rename, holding a file handle, has to be allowed to unwind. So a stop is a request
the job honors at a checkpoint it chose, and the engine learns the outcome only when `run()` returns
or raises.

An earlier design kept the request in the engine and handed the job a `control.checkpoint()` that
raised. It was replaced because of one question it could not answer: **can this stop still be taken
back?** A cancel that has merely been recorded is retractable; a cancel the job has read and begun
undoing work on is not — and that distinction lives entirely inside the job. An engine holding the flag
cannot tell the two apart, so it must either refuse every retraction or risk telling a job that is
mid-rollback to carry on. Moving the state into the job makes the question answerable by the only
party that knows: `resume()` returns whether it was in time.

**A job may stop being cancelable** (#738), for the same reason: only the job knows when a cancel can
take nothing back. A move past its point of no return -- its copy promoted and its original detached
([[mounts-and-storage#staged-move]]) -- has nothing left to undo, and finishing is the only safe way
out. It says so on its status, `JobStatus.cancelable`, and `cancel()` refuses from there; a surface
reads the bit and offers no Cancel (§8). A pause stays allowed, and a quit's teardown still asks the
job to stop at its next checkpoint, from which it resumes (§7).

**The refusal is the job's answer, as a late `resume()` is**: `cancel()` returns whether it was taken, decided
under the job's own lock, so a cancel pressed as the step begins is either obeyed before anything changed or
refused -- never taken and then lost. `TaskJobBase.point_of_no_return()` wraps such a step: a cancel already asked
for stops it before it begins, none is taken inside it, and one is taken again when the step failed. It tells the
engine as the step begins and as it ends, through `JobControl.changed` (#769), so the row offers Cancel exactly
while the job takes one. A job that stays past the point overrides `cancelable`. A refused cancel changes nothing on
the row, a pause already asked for included, and a cancel the job had taken before it learned it was past the
point -- a move finding after a crash that its copy was promoted -- is passed over. Removing the row stays allowed
(§4.1).

**A cancel the run never saw is still the job's to obey** (#769). One landing after the run ended paused or
waiting, before the engine wrote that down, turns the row canceled, and the job is given up on as an idle one is
(`abandon()`). A `resume()` coming after the job obeyed a cancel takes back the request, not the cancel: the run
undoes what it must on its way out, as for any cancel.

> [!NOTE]
> Three methods are therefore called **on a different thread from `run()`**, and only ever on the one
> job that is running. A job that keeps mutable stop state owns its own locking — which is why
> `TaskJobBase` exists and why most jobs should inherit it rather than implement the protocol. It is
> the same eleven lines every time, and this reverses the earlier *"a plain object rather than a
> subclass"*: that was right when a job owed two members and is not right now that it owes six.

### 3.1 A paused job returns; it is not parked

[[[appendices.task-queue#cursor]]]

Pausing the running job must park it **and let the next one start**, and resuming must *continue* it
rather than start it over. The obvious reading is that the paused job's Python stack has to be kept
alive — a thread each, a run token handed between them, a rewritten worker loop. That was the first
design and it was **rejected** after reading DownThemAll's manager, which holds no continuation in
memory at all: its `resume()` simply puts the item back in the queue, and byte-level resumption is
delegated to HTTP range requests.

**A cursor does the same job here.** A job asked to pause *returns* from `run()`; on resume, `run()` is
called again and the job picks up from whatever it kept. There is no stack to hold, so:

- **The worker loop is unchanged.** No run token, no thread per paused job, no thread held for a parked
  stack. §2 was untouched by this, which is the clearest evidence it was the right call; the threads §2 has since
  gained serve chains, not paused jobs (#563).
- **In-session pause and across-restart resume are the same mechanism** — both re-enter `run()`. That is
  what makes them one feature instead of two.
- **The cost is paid selectively.** A job with nothing kept starts over, which is honest and costs
  nothing to implement; a job that wants better implements it. Nothing is imposed on every future client.

The rejected alternative would have held a Python stack and every open file handle per paused job, to
buy granularity finer than a checkpoint that nothing had asked for.

### 3.2 The job class is the unit of responsibility

[[[appendices.task-queue#job-responsibility]]]

How a cursor is shaped, where it is kept, what `run()` does on re-entry, when a stop takes effect, and
what a job undoes when it stops part-way are **one class's business**. The engine never sees a cursor
and has no opinion about one, and it does not hold the stop request either — both would put it in the
middle of something it cannot be right about. Stated as a rule because it is what keeps the protocol
from growing: **a new kind of resumable work is a new class, not a new engine feature.**

This is why `JobControl` has only five methods. Progress is the only thing the engine genuinely needs
from a running job, because it cannot observe it and a view cannot draw without it. Three of them say it:
`report` the figures, `begin` (#738) a new step, which starts them over, and `pace` (#738) the speed and the time
left. The engine carries what they say and works none of it out; `TransferPace` is there for a job to measure
with. The fourth, `capture` (#736), is a written-down job saying *my state is worth writing now*, which only the
job can know (§6.1). The fifth, `changed` (#769), says that what the job says of itself on its status changed --
whether a cancel can still take it back -- so the engine reads it again. Everything else a job might want to say,
it says by returning or raising.

Exactly one bit crosses that boundary, and it is named for a *consequence* rather than a mechanism:
`resumes_where_it_stopped`. Nothing outside the class may assume there is a cursor at all, and the only
question a surface has a legitimate interest in is *will pausing this cost the work done so far?* — so
a dock can say so before someone pauses a forty-minute sweep that will start again.

**Starting over is a supported answer, not a defect.** A verify job that records only which manifest it
checks against is correct, and pausing it is *wasteful* rather than *wrong*. Requiring every job to
resume in place before it could be paused would be exactly the constraint-on-every-client this design
keeps refusing.

A second bit crosses on the same terms, and for the same reason: **`progress_unit`, what this job's
`report` counts** ([#248](https://github.com/borco/rehuco/issues/248)). `done` and `total` are bare
numbers, so a run hashing four gigabytes and a sweep over forty resources are one pair of integers to
everything downstream; a surface handed both has to guess, and draws one of them wrong. The job is what
knows, so the job says — once, at enqueue, like everything else here.

It is a **unit, not a rendering**. Core says what is being counted and nothing about how wide a bar is,
what a byte count is spelled as, or whether anything is drawn at all — §1 would be violated by any of
the three, and the engine would gain a formatting dependency it has no use for. `""` is the honest
answer for a job whose progress is one step, and it means *draw nothing*: a bar jumping from empty to
full says less than the state column beside it. Which unit names exist is deliberately open rather than
a closed set, so a job this package never heard of can declare its own; §8 says what a surface does
with one it does not recognize.

Two more declarations are read beside these at enqueue: `source`, the `.rehu` this job is about — the job's
own declaration, so there is one answer and nothing to keep in step — and `safely_interruptible`,
whether stopping it part-way leaves nothing behind. That last is **distinct from *revertible***: a
conversion undoes itself on failure ([[acquisition-tooling#convert-mechanics]]) and is still not safely
interruptible, because it has touched the directory. The undo is the job's own, exactly as the cursor
is; the engine only ever *asks*, and never learns what unwinding means.

**`source` is the one declaration that is re-read** ([#241](https://github.com/borco/rehuco/issues/241)).
Every other answer is fixed at enqueue, because one that changed while the job ran would rewrite a row
somebody is looking at. `source` is not that kind of answer: it names *where the work is* rather than
describing the work, and a rename moves that while the job runs. A row still naming the old folder would
send a reader somewhere that no longer exists — so `resync_sources()` re-reads every job's source and
announces the ones that moved. Whoever performed the rename calls it; the queue does not go looking, and
never learns what a rename coordinator is.

**`label` is re-read in one case** ([#743](https://github.com/borco/rehuco/issues/743)): a move sent to another place
with its copy kept is the same job in the same row, named after where it goes. Whoever sent it calls
`resync_label()` for that row, which is announced and saved.

That re-read **overlaps `run`**, unlike everything else here, so a job whose source can move must answer
from something safe to read on another thread. That is what a `ResourceLocation` is for, and why such a
job holds one instead of a path.

**A reader outside the queue joins the same barrier** ([#347](https://github.com/borco/rehuco/issues/347)).
The Content Images dock's archive cache keeps handles open *between* reads, which no `holding()` block
covers, so a rename counted zero holders and ran straight into them: NTFS refused the directory, and the
banner said only "Access is denied". It now takes part from both ends. A read runs inside `holding()` and
closes its handle before leaving when a rename is waiting. A handle nobody is reading is closed by a
**yield listener**, which the coordinator calls once the flag is up and before it waits. That listener
never waits on a reader: the GUI thread is usually the one renaming. Archives open at tracked locations,
so a read paused by the rename resumes at the new name instead of failing, which matters because a
failed read is recorded as unreadable for good.

**An idle app holds no handle under a resource** ([#355](https://github.com/borco/rehuco/issues/355)),
because only an in-app rename can ask a reader to let go. Explorer, a second host on the same share, or the
node cannot. So the archive cache closes its handles a couple of seconds after the last read, and at
once when the dock is hidden. The same goes for the process's **working directory**, which is a handle
too: Explorer starts the app inside the folder it opens. So the app leaves that directory at startup, and
a rename steps out of any directory it is about to move. When a rename is still refused over an open
handle, the banner's magnifier opens a dialog that asks who holds the resource
([#505](https://github.com/borco/rehuco/issues/505)): each program found with *Show App* and *End Task*,
Rehuco itself, or, when nothing can be found, a hint about an Explorer window showing the folder. Programs
holding its files come from the Restart Manager; for a folder, so do the ones holding the folder itself or
anything in it — a shell standing in it holds no file — found by walking every handle on the system, as
File Locksmith does. The question is asked only on that click: listing the files over a share and walking
the handles take seconds. **Rehuco never stands in its own rename's way**: a file it still holds, or its working
directory inside the folder, is a bug — the dialog says so and the find is logged at error level, never offered
as a state to inspect. A step refused over a transient lock (a scanner reading a freshly scraped file)
is retried for under a second before anything is reported.

### 3.3 One pause concept, and requests kept apart from states

[[[appendices.task-queue#pause-concept]]]

`pause()` asks **every unfinished job but a waiting one** to pause (§3.5); the per-job pair asks one. There is no
separate queue-wide flag, and dispatch consults per-job state only — which
is what lets pausing one job leave the rest running, and lets a job enqueued afterward start
immediately. `queue.paused` is a **derived convenience** meaning *there is unfinished work and all of
it is paused*, waiting jobs aside; it gates nothing, and it is false on a queue holding nothing unfinished, since a
vacuous truth would read as *the queue is held*.

**One request slot, not two flags.** A job is asked for at most one thing at a time and the latest
instruction replaces the one before it: asking a canceling job to pause *downgrades* the request,
asking a pausing job to cancel escalates it. Two independent booleans could express *cancel and pause*,
which is not a state anything can act on and not a state a dock can draw. What was asked is carried on
the status as `stop_requested`, a fact separate from the state, so a watcher can be honest before the
job has obeyed.

Three consequences, all visible from outside:

- **A job that never looks at its request cannot be interrupted.** It runs to completion, and is
  reported `done` — reversing #201's *"a canceled job must never read as done"*. The request was not
  acted on and the work genuinely finished; reporting it `canceled` would describe an intention rather
  than an outcome. Nothing is lost, because the request is on the status.
- **A stop does not stop anything the moment it is asked.** The running job keeps running until it
  yields. That is why `paused` is a state of the *job*: a job that has not acted yet is genuinely still
  running, and collapsing the two would hide the difference from the person watching.
- **A stop can be taken back until the job has looked at it.** `resume()` on a running job asks, and
  the job answers: *not yet acted on* means it carries on as though nothing was asked, which is what
  makes Cancel-then-Resume a recoverable mis-click rather than a lost job. *Already stopping* means no
  — and it is the job that knows, because reading its request is an acknowledgment and a job reads it
  in order to start tidying up.
- **A refusal after a pause still costs only a re-entry, and the engine spends it.** The job's raise
  and the engine's recording of it are two moments with the job's own cleanup between them; a resume in
  that gap is refused, but a pause that far along has destroyed nothing, so the job is re-queued when
  the outcome lands. A refusal after a *cancel* stands: the job may already have undone work, and Retry
  is the honest recovery. Likewise a cancel arriving in that gap wins over a pause already unwinding —
  recorded onto a parked job it would be stranded, since nothing ever picks a paused job up.

**The bulk `resume()` never un-cancels anything.** It is the inverse of the bulk `pause()` and touches
only jobs whose pending request is a pause; retracting a cancel is something you ask of one row.
Sweeping a multi-selection and resurrecting a job the user canceled ten minutes ago would be a
surprise, and the per-job call is exactly as easy to reach. Neither bulk call touches a waiting job (§3.5).

**`autostart` is not a pause** (#770): it is the app's switch for a scheduled quit (§7), never a user's control. Turned
off, no job starts — a queued one stays queued, and a waiting one stays waiting past the end of its wait — while every
running job runs on, so no row changes state and the queue is written down as it stands. A queued 0 that cannot start
asks no running job to give way. Turned on, the workers carry on and each wait that has ended goes back in line. A job
enqueued with `always_starts` — the scheduled quit's own row, and every save — starts all the same. It is `True` for a new queue and
never written down.

`SCHEDULED` is deliberately **not** a state: queued and scheduled are the same concept — a job waiting
its turn — and a resumed job is `QUEUED` like any other. There is likewise **no force-start**. The
queue runs exactly one job at a time per chain (§2), so its order already *is* the answer to "what runs next"
in that chain: resuming a multi-selection schedules them all and the topmost of each chain starts, and to run a
specific job now you move it to the top. Forcing would have to mean running two jobs of one chain at once, which is
the one thing this component is specified not to do. A priority (§3.6) does not force either: for a 0 the
running job stops first.

### 3.4 Reordering applies to what has not started

[[[appendices.task-queue#reorder]]]

A queued, paused **or waiting** job moves: none is executing, each is still waiting its turn, and refusing
to move one of them would be an arbitrary difference between jobs that are equally not running. A
running job cannot be made to have started later than it did, and a finished one has no position left
to matter. A move aimed above the running job is **clamped rather than refused**: the request is
honest, only its index reaches too far, and placing a job ahead of the one already running would
promise an order the queue cannot deliver. With priorities (§3.6) a move counts among the jobs of one
number only, and a child is never moved above its parent (§3.7).

### 3.5 A wait is the job's own *not now*

[[[appendices.task-queue#waiting]]]

- [#497: feat(agent): saves as jobs — apply a payload to a record, off the GUI thread, persisted, Pending saves](https://github.com/borco/rehuco/issues/497)

A job that cannot proceed now, for a reason that will pass — a share not answering, a lock held elsewhere — raises
`JobWaiting(reason, retry_after)`. The engine records the seventh state, **`WAITING`**, with the reason as the row's
message, and puts the job back in line (`QUEUED`) once `retry_after` seconds have passed. It is the outcome of a run,
like `JobPaused`, not something asked of a job from outside. Neither of the states beside it fits: a failure is kept
for someone to act on (§4.1), and a share switched off for the night is nothing to act on; a pause is a hold the user
made, which nothing lifts by itself.

**The wait is timed by the chain's own worker** (§2). A chain holding a waiting job never goes idle: its thread sleeps
until the nearest wait ends, puts every job whose wait has ended back in line, and runs what is queued meanwhile — a
waiting job holds no thread and blocks nothing behind it.

**The per-job calls act on it; the bulk ones leave it alone.** `resume_job` on a waiting row is *try now* — back in line
at once rather than when the wait ends — while pausing one holds it (`PAUSED`) and canceling it cancels it. The bulk
`pause()` and `resume()` skip it, and `queue.paused` ignores it, because quitting pauses everything before the queue is
written (§7): a save waiting for its share must come back waiting, not held. A pause or a cancel asked while the job
is running, which then reports a wait, wins — the job ends `PAUSED` or `CANCELED`, as asked.

**A job may also pause itself, saying why** (#682): `JobPaused(reason)`, for what will not pass by itself and is not a
failure either — a library scan meeting a challenge page, a disk that filled
([[acquisition-tooling#library-scan-stops]]). The job ends `PAUSED` with the reason as the row's message, held like any
pause until the user resumes it, which clears the reason and runs the job again; canceling it, or a cancel or a late
resume landing as it unwinds, clears it too. A pause asked from outside carries none, so a row's message never says
something the user already knows.

### 3.6 Each job has a priority, and 0 stops the job that runs

[[[appendices.task-queue#priority]]]

- [#748: docs: spec task priority and preemption: an urgent job pauses a running one and resumes it after](https://github.com/borco/rehuco/issues/748)

*Built* in the engine (#763, #764, #765) and in the agent's numbers, merging and dock (#766); what is left is #767's,
in the table at the end of this section.

**A job is given its priority when it is made: a number, and the lower one runs first.** The same kind of job can so be
asked for by the user or queued by a wizard, and wait differently.

| Priority | Jobs |
| --- | --- |
| 0 | a checksum verify or generate asked for from a document or the Roots view; a record's move within one volume, a rename run as a task ([[mounts-and-storage#safe-move-rename]]) |
| 5 | every job not given another: a copying move, a sweep over a folder, a library scan, a rebalance, a save, a root scan the user asks for with *Scan* |
| 10 | what the import wizard queues: the conversions and the checks that follow them; an image scan the user asks for (#802) |
| 15 | a root scan the app queues by itself: a catalog opened, a root added or mapped elsewhere, a notifier that lost events |
| 20 | an image scan queued by closing a record with images left to extract (#804) |

The numbers in between, and above, are for jobs to come. A move within one volume is 0 because it is usually over at
once, and would otherwise wait behind another record's copy; one that turns out to cross devices becomes a copy in its
own row and keeps its 0.

An image scan is a 10 because it is long and nobody waits for it: what a viewer needs is extracted ahead of it whatever
its number ([[reference-images#extraction]]). One asked for while a 20 of the record is queued makes that one a 10; a
record closed again adds nothing to either.

**A dropped URL needs none of this.** Its fetch is not on the queue ([[acquisition-tooling#scrape-job]]), so it never
waits behind a job.

#### Which job runs next

**Of a chain's queued jobs, the one with the lowest number, and of those the topmost.** A job of priority 0 at the end
of the list runs before every 5 above it. It is still one job at a time per chain (§2).

- **Rows stay where they were put.** Moving one up or down (§3.4) changes its turn among the jobs of its own number
  only, so moving a job to the top no longer runs it next while a lower number is queued.
- **A job that has a parent is passed over until that one has succeeded** (§3.7): an import's check follows its
  conversion whatever the rows or the numbers say.
- **A job that cannot start is as if it were not in line.** Paused, failed, canceled, waiting, or held by its parent, it
  stops no running job and holds back no job of any number: under a failed 0, every 5 runs as if the 0 were not there.
  It and its children wait until what holds it is put right.
- **Asking again for what is already queued adds no row**: the one there takes the lower of the two numbers
  ([[data-model#checksums]]), and the jobs it waits for take it too (§3.7). So a Verify pressed on a converted document
  whose import check is still queued makes that check a 0. A row the user paused stays held; one held only because the
  app restarted (§6.3) goes back in line.

#### One scan per root

**A root has one unfinished scan, whoever asks for it.** A request for a root whose scan is queued, waiting or running
is merged into that one by the rule just above, so a *Scan* the user presses brings a 15 to 5. Two requests are for the
same scan when they name the same cache, root and folder, never by the row's label, so one restored after a restart, or
queued before its catalog was closed and opened again, is found too.

- **The scan after a clear is its own** (#717): it is queued even when one is there, since that one may run before the
  clear and have its rows wiped. The clear is its parent (§3.7). Later requests are merged into it.
- **A request merged into a running scan adds no second one**, as today: what changed in a folder the scan had already
  passed is found by the next scan.

#### Priority 0 stops the running job

> A running job of any other number is asked to give way while a job of priority 0 is queued in its chain, and no
> longer.

Only 0 does this, and only one that can start: a 0 still held by its parent (§3.7) stops nobody. A 5 runs before a
queued 10 and waits for a running one. Nobody touches the Tasks dock, since the
stopped job goes on by itself afterward, and **nothing already done is done again** but the file, or a sweep's record,
in hand.

- **One 0 never stops another**: they run from the top down.
- **A 0 canceled, removed or paused** before the running job stopped takes the asking back, and that job goes on.
- **Retry, Resume and *Try Now* on a 0** queue it, so the running job is asked again.
- **A 0 that waits (§3.5) holds nobody up.** The stopped job goes on meanwhile, and is not stopped again when the wait
  ends, which the chain's worker sees only between two jobs. *Try Now* stops it.

#### Which jobs give way, and when

**Only a job that resumes where it stopped** (`resumes_where_it_stopped`, §3.2). One that would start over, as a root
scan, an import's check or a sweep with no window does, finishes first, and the 0 runs right after it. So does one that
has no checkpoint to stop at. The user can still pause either by hand.

**A copying move gives way only while it copies files.**

| The move is | What it does |
| --- | --- |
| checking the original | finishes the check, then gives way before the first file |
| copying | gives way at the next chunk; the file in hand is copied again |
| checking the copy, or putting it in its place | runs to its end: a check stopped would start over |
| past its point of no return (#738) | runs to its end |

**Going on costs no second read of what was copied** (#764). Within one session a copy passes over each file it has
already written, or read back, whole, while the original and the copy still have the size and date they had then; the
record's own `.checksum` is written again all the same. Nothing is taken on trust: the check of the copy reads every
file before the original is touched. After a restart, which keeps none of this, a copy reads back every file already
at the target, to compare it with the record. In code: `CopiedWhole`, on the `CopyJournal` and never saved.

**A verify or generate of the very record being copied** stops the move as any other does. It works on the original,
which is whole until the promote, as it does today when the user pauses the move by hand. The `.checksum` it wrote is
copied again as the move goes on, and the copy is checked against that one.

**Giving way is not a pause.** The job is asked apart from the one request slot of §3.3, and whatever the user asks
wins over it: a pause holds the job, a cancel cancels it. Asked to give way and nothing else, it unwinds through
`JobPaused` as it would for a pause, and the engine records `QUEUED`, not `PAUSED`. From there:

- it goes on when its turn comes, by its number and place, as any queued job does;
- pausing or canceling it is pausing or canceling a queued job;
- **a job the user paused is never resumed by this**, since nothing here resumes a paused job;
- `queue.paused` is untouched, and so are the bulk calls;
- a job that meanwhile waits, fails, or pauses itself with a reason ends as it says.

In code: `TaskJob.priority`, an `int` given to the job as it is made and read once, as it is queued;
`TaskQueue.lower_priority(serial, priority)` for a row already there; `TaskJob.give_way()` and its taking back, `go_on()`,
which only record, as `pause()` does. The four numbers are named constants of `rehuco_core.tasks`, and nothing but 0 is
compared with a constant. `TaskJobBase` keeps the request and looks at it in `checkpoint()`, after the user's, while its
`can_give_way` is true: `resumes_where_it_stopped`, unless a job narrows it, as the move does.

#### What the Tasks dock shows

```text
 State   Task                           Info
 queued  Move - Blender Course          Stopped for: Verify checksums - Sculpting
 queued  Scan - TUTORIALS_KRITA
 paused  Sweep checksums - D:
 >       Verify checksums - Sculpting   [####------]  1.2G / 3.0G
```

- **The stopped job is queued, not paused**: the queued glyph and color, and *Stopped for:* with the label of the job it
  stopped for as its message, over the whole Info cell as a wait's reason is. The reason goes when the job runs again,
  or is paused or canceled.
- **Until it stops, its row reads as running**, with nothing pending on it that Resume could take back.
- **A row's tooltip names its priority**, since the order of the rows no longer says by itself what runs next.
- A move's task button in the path row ([[plugins#tutorial-plugin]]) follows its row, the reason in its tooltip.

#### Quit, crash and restart

**The number is in the queue file**, beside the row's label; a file without one, from an older build, reads as 5. The
stopped job needs nothing more: it is there as a queued one, with the state it stopped in. After a quit or a crash both
jobs come back as unfinished work does (§6.3), held, or queued with *resume tasks on restart*, the 0 running first;
resumed by hand, a 0 still stops the job that runs. A crash before the running job stopped is a crash of a running job.

**Whose hold a paused row is in is in the file too** (#763): a row someone paused, by itself or with the whole queue,
or that paused itself saying why, is marked `held`; the pause a quit asks is the app's, and its rows are not. So a row
asked for again after a restart goes back in line when only the restart held it, and stays held when someone did. A
file from an older build marks nothing, and every hold in it reads as the restart's.

#### What stays as it is

**Saves** are in chains of their own, and never waited behind a disk job.

**A library scan still gives the persona browser up by its own lease** ([[acquisition-tooling#library-scan-job]]). What
it shares with a drop is a browser profile, not a chain: the queue never sees the drop, and the scan lets go between two
items without ending its run. Its chain has no job of priority 0, so a rebalance of buckets still waits for a scan to
end ([[mounts-and-storage#bucket-rebalance]]).

#### The issues that build it

These build §3.7 too. Each is read again against the code of the day. All six are for 0.5.1 and branch from `rehumove`
until it is merged.

| Issue | Model | Size | Needs | Work |
| --- | --- | --- | --- | --- |
| [#763](https://github.com/borco/rehuco/issues/763) | `opus` | M | — | core: `priority` on the job, its status and the queue file; the next job chosen by number, then place; `ask_again` (`lower_priority` since #771); `give_way`, the move's `can_give_way`, the reason on the stopped row; a job that cannot start stops and holds nobody |
| [#764](https://github.com/borco/rehuco/issues/764) | `opus` | S | — | core: a copy resumed in the same session passes over the files it already wrote or read back whole |
| [#765](https://github.com/borco/rehuco/issues/765) | `opus` | M | [#763](https://github.com/borco/rehuco/issues/763) | core: the uid and the parent in the queue and its file; a child held until its parent succeeds; its number and row kept under the parent's; the tree moved and removed together |
| [#766](https://github.com/borco/rehuco/issues/766) | `sonnet` | M | [#763](https://github.com/borco/rehuco/issues/763) | agent: the number each surface gives its jobs; an asked-again row taking the lower one; one unfinished scan per root, 5 when the user asks and 15 when the app does; the priority and *Stopped for:* in the dock and the path row's tooltip |
| [#767](https://github.com/borco/rehuco/issues/767) | `sonnet` | M | [#765](https://github.com/borco/rehuco/issues/765) | agent: an import's check as the child of its conversion, a root's scan as the child of its clear; importing again adds no pair; *Retry Failed* retries the row; *Waiting for:* in the dock, and the dialog listing what a Clear of a parent deletes |
| [#768](https://github.com/borco/rehuco/issues/768) | `sonnet` | XS | — | core, a bug: the import's scan lists a folder twice, to convert and to retire its manifest, when a record with a `.rehu`, a `.checksum` and a manifest still has its `.tc`; by [[acquisition-tooling#tc-to-rehu]] the conversion retires the manifest, so no retirement is planned beside one |

### 3.7 A job can wait for its parent

[[[appendices.task-queue#parent]]]

- [#748: docs: spec task priority and preemption: an urgent job pauses a running one and resumes it after](https://github.com/borco/rehuco/issues/748)

*Built*: the engine's rules (#765); the import's and the clear's children, *Waiting for:* and the dialog before a
Clear (#767); a child's number taken by the jobs it waits for (#771).

> A job queued with a parent never starts before that parent has finished successfully.

Some jobs are right only after another one: an import's check needs the record its conversion writes, and the scan of a
root pointed at another folder would have its rows wiped by the clear meant to run before it. Today only the order of
the rows says so, and a move in the dock, or a pause of the first job alone, undoes it.

| Parent | Child |
| --- | --- |
| the conversion of a `.tc` | the check of its content ([[acquisition-tooling#tc-to-rehu]]) |
| the clear of a root's cached rows | the scan that fills them again ([[mounts-and-storage#rehuroot]]) |

A job has one parent at most, in any chain, and may be a parent itself. **The engine holds the child back**, wherever
its row is: a queued child whose parent has not finished is passed over when the next job is chosen. The places and
numbers below keep the dock telling the same story; they are not what the rule rests on.

- **A child never has a lower number than its parent**, so it never has the higher priority: it is queued with its
  parent's number or a greater one. **Asking again for a child lowers the jobs it waits for** (#771): its parent,
  that one's parent and so on up take the lower number too, so a Verify pressed on a record still being imported
  makes the import a 0 as well, and the check runs right after it. Their other children keep their numbers. A
  running parent takes the number too, so a pause, a quit or a restart loses nothing of what was asked. A parent
  held follows the row's own rule (§3.6): one the app held goes back in line, one the user paused stays paused,
  with the lower number.
- **A child's row is never above its parent's.** Moved up, it stops right below it. A parent that is moved, up or down,
  takes its children and theirs along, right below it and in the order they had.
- **A parent paused, waiting, failed or canceled holds its children**, which stay `queued` and show *Waiting for:* with
  the parent's label, and hold nobody up meanwhile (§3.6). They are not paused: once the parent is resumed or retried
  and succeeds they run by themselves, and one the user paused is still paused.
- **Resume on a paused child** puts it back in line, where it still waits for its parent.
- **Removing a parent that has not succeeded removes its children, and theirs, too**, since they could never run. In the
  dock that is a Clear of a failed or canceled parent, and **a dialog lists every task about to be deleted first**: the
  selected ones, and below each the children that go with it. Cancel, its default button, deletes nothing. One Clear
  asks once, whatever it takes, *Clear failed jobs* and *Clear all finished jobs* included. A Clear that takes no such
  children asks nothing new.
- **The *clear failed tasks* restart setting keeps a failed parent that still has children**, since nobody is there to
  answer the dialog.
- **A parent that succeeds lets its children go**: the link is dropped, so clearing finished rows touches no child, and
  a child asked for again from then on takes the lower number as any job does.

**The link is saved.** A row's serial starts again at each launch, so a job also has a uid, written to the queue file
with its parent's. A child whose parent does not come back (§6.3) is dropped with it and counted in the same log line.
A file from an older build has neither: its jobs get a uid and no parent.

**The import wizard asks again like any other surface.** A record whose conversion is still unfinished in the queue gets
no second pair, and *Retry Failed* retries the failed row, whose check is still waiting below it.

In code: `TaskQueue.enqueue(job, parent=serial)`, refused for a serial no row has, and linking nothing to a parent
already `done`; `JobStatus.parent`, the serial of the job a row waits for, and its `message`, *Waiting for:* with that
job's label while the row is queued. `TaskQueue.removed_with(*serials)` names what `remove` would take along, for the
dock's dialog. The queue file writes each row's `uid` and a child's `parent` as its parent's uid; a child comes back
only under a parent restored above it, so no file can close a loop.

### 3.8 A changed or removed root, and its jobs

[[[appendices.task-queue#root-change]]]

- [#772: feat: each kind of job says what a changed or removed root means for it](https://github.com/borco/rehuco/issues/772)

> Each kind of job says what a change of a root it names means for it; the user may say otherwise, task by task.

A job queued for a root can outlive it: a scan of the old folder, left waiting, would run after the clear and fill the
root with the old folder's rows. So a job that is about a root **names it by the root's identity**, saved with the job,
and says one of three things: it is *canceled* unless kept, it *stays* unless canceled, or it *goes on* and is not
offered.

| Job | Offered | Ticked to stay |
| --- | --- | --- |
| a move or copy into the root that did nothing yet | yes | yes |
| a scan, a clear, or a sweep of the root's own folder; waiting or running | yes | no |
| a bucket rebalance or a library scan; waiting or running | yes | yes |
| a move that started, a move out of the root, the removal of a root's cached rows | no: it goes on | |
| any other job, a conversion, its check, a verify or a generate of one record and a save among them | no: it names no root | |

- **Remove Root and a change of location ask first** ([[mounts-and-storage#rehuroot]]). When unfinished tasks name the
  root, the question lists them in one table, in the Tasks dock's order, with that dock's state icons and a *Kind* that
  tells moves, scans and library work apart. A ticked task stays; the others leave the queue, their rows with them, a
  running one stopped first. Cancel, the default button, changes nothing. With no such task the plain question is asked.
- **A child shares its parent's tick** (§3.7), since it could never run without it.
- **The queue is read again once answered.** A task that finished meanwhile is left alone; one queued meanwhile gets
  what its kind says; a move that started meanwhile goes on, as does any job that can no longer be canceled.
- **The tasks go after the change is saved and before its own jobs are queued**, so a change that failed drops nothing,
  and the clear and the scan it queues are never among the tasks it drops.
- **A removal is one catalog's**: another catalog's jobs for the same root are neither offered nor dropped. A change of
  location is the root's, so every catalog's are.
- **A sweep names a root only when the folder picked is that of a root of the open catalog**, not one inside it or
  above it. A sweep saved before #772 names none.

A move or a rebalance that names a root still refuses its change of location ([[mounts-and-storage#rehuroot]]), so only
scans, clears, sweeps and library scans are ever offered there. A rebalance or a library scan kept for a removed root
pauses, saying to add the root again.

In code: `RootedTaskJob.roots`, each a `JobRoot` with its `RootChange`; `tasks_of_root(queue, root_id, catalog)` lists
the tasks offered.

## 4. A failure costs its job and nothing else

[[[appendices.task-queue#failure]]]

An exception escaping a job is caught, recorded on that job as `failed` with its type and message, and
written to the log at ERROR — then the next job starts. A queue that stopped on the first
failure would strand every job behind it, which for a bulk conversion means one unreadable file halting
a run of thousands.

**A failure the code expects is one line; a bug keeps its traceback** (#719). An `OSError` (the disk refusing: a
verified copy that did not prove out, a lock held elsewhere, a permission) or a `JobFailed` (the job refusing: a root
not mapped on this machine, a record changed on disk since it was read, a file this build cannot read, a move into the
record's own folder) is a result of the job, and its log line is the job's label and the message, with no traceback. A
job raises `JobFailed` for its own refusals, `from` the error it reports, so a refusal that some library spells as a
`ValueError` is still read as one.
Anything else is a bug in rehuco: logged at ERROR **with its traceback**, to be fixed, never quieted.

The log is deliberately where the detail lives ([[appendices.logging#what-is-logged]]): a status carries
the sentence, the log carries the failure line — and a bug's traceback — and a job's records land under the scope it
was enqueued in (below), so a failure while working on a document is readable in *that document's* log.

### 4.1 A failure is kept, because it is the thing worth acting on

[[[appendices.task-queue#kept]]]

**Jobs leave the queue only when told to. Nothing sweeps.** A failed or canceled job is usually
retryable — a verify that ran before its generate fails for a reason that stops being true, and the fix
is to run it again — so dropping it would throw away exactly the row a reader came back for. `remove`
is the only way out, and `retry` puts a finished job back to `queued`, clears its message and progress,
and calls the job's `reset`, which decides what the second run starts from: most jobs start from the top, while a
move keeps the copy it wrote, and one done with leftovers removes only those (#634, #712).

**Whoever queued a job may fail it before it runs** (#739): `fail(serial, reason)` marks one still queued as failed,
its row kept with the reason and retryable, as a refusing `validate()` does. A copying move uses it when its root's file
cannot be given the temporary folder's name, so the reason shows at once and not when its turn comes. One that started
meanwhile is left alone: its run meets the same cause and fails itself.

**A job that must not run again says so** (#743). `TaskJob.retryable`, true unless a job says otherwise, is on the
row as `JobStatus.retryable`, and the dock's Retry -- toolbar and menu -- is offered only where it is true; `retry`
does nothing for the others. A move is not retryable once another place was chosen for its record, since running it
would take the record to the place given up, nor once it is done with only something left elsewhere, which a second
run would not remove. It is the job's answer, so it holds after a restart.

Re-entering a job blindly is safe because a job that changes anything guards its own re-entry — a
conversion refuses to start over a leftover backup ([[acquisition-tooling#convert-mechanics]]) rather
than trust the caller not to ask twice.

**A job given up on while it is not running is told so, when it asked to be** (#339). A queued, paused or
waiting job that is canceled or removed never runs again, so it has no run left to tidy up in. A job
satisfying `AbandonableTaskJob` — a second protocol, like `ReportingTaskJob` — gets one call, `abandon()`,
with the queue's lock held, and does its taking back elsewhere: a queued, waiting or paused verified move
removes its staged copy and gives its reservation back, unless the dock was told to keep the copy, which
keeps both, and one past its point of no return finishes removing the original ([[mounts-and-storage#safe-move-rename]],
[[mounts-and-storage#staged-move]]). Every other job is untroubled, as before; the
running job still hears through `cancel`, and is given up on too when its run had already ended paused or waiting as
the cancel came (#769). One that refuses it (#738) goes on without its row, and is given up on the same way if its
run then pauses, waits or fails: nobody is left to resume or retry it.

**A finished job that holds something gives it back when its row is cleared** (#744). Being finished, it is never
abandoned, yet a failed or canceled move still holds the place it reserved. A job satisfying `ReleasableTaskJob` --
a protocol of its own, like `AbandonableTaskJob` -- gets one call, `release()`, as `remove` drops its finished row,
with the queue's lock held; it does its giving back elsewhere, and what it raises is logged. A move with no copy kept
gives its reservation back; one whose copy was kept keeps it ([[mounts-and-storage#staged-move]]).

**What a job left part-way is asked about before it is given up** (#634). A job satisfying `PartialOutputJob` — a
third protocol, the engine never calls it — names where its partial output is (`partial`, read without touching a
file), and is told before a cancel whether to keep it (`keep_partial`) or, as a finished row is cleared, to remove it
(`discard_partial`). The dock asks: the output's place is first asked whether it answers, on daemon threads, and one
that does not is said to stay, for the owner to remove by hand; one that does is offered both ways, removing it the
default.

Removing the *running* job is the sharp edge. Cancelation is cooperative, so a detached job may still
be inside `run()` for a checkpoint or two; the engine **drops its terminal notification**, because
telling a listener that a row it deleted has just been canceled would announce a job that, as far as
anyone watching is concerned, no longer exists.

## 5. The caller's context travels to the worker

[[[appendices.task-queue#scopes]]]

[[appendices.logging#scopes]] states the obligation this component owes and names it directly: *"Any
component that runs work on another thread on a caller's behalf — the task queue above all — owes its
jobs that capture, or their records land under nothing and the resource's own log stays empty while work
is being done on it."*

So the caller's `contextvars` context is copied at **enqueue** — not at start, which happens on the
worker where the caller's context is already gone — and the job is run inside it. `copy_context` is
generic: the engine never learns what is in a context, only that the caller's belongs to the work. That
is also what keeps this out of `borco-pyside`'s reach and leaves `rehuco-core` importing nothing new.

**The job adds a scope of its own, inside the caller's.** Running the job, the engine opens a **job scope** — the
job's serial — nested inside the captured context, so every record the job logs carries the document it was
enqueued for *and* the job that made it ([[appendices.logging#scopes]]). That is what lets one record be read
three ways ([[appendices.logging#surfaces]]): from the Tasks dock, by selecting the row; from the document's own
log; and from the window's. The engine still learns nothing about what a scope means — a serial is one more
opaque key, opened with the same `LogScope.open` any caller uses.

## 6. The queue survives a restart, for the jobs that opt in

[[[appendices.task-queue#lifetime]]]

- [#238: feat: queue persistence — a job registry, serializable jobs, and validation on start](https://github.com/borco/rehuco/issues/238)

The queue is **written to disk**, and behaves like a download manager's: close the app, reopen it, the
list is still there. Nobody has to remember what they had planned, and nobody is held hostage by a
running queue at shutdown.

**This reverses what this section said until #238**, and the reversal is recorded with both halves so
the trade stays visible. The old text rejected persistence because it *"would make every job a
registered kind plus serializable arguments — a constraint on every future client, bought for the
resumption of one interrupted sweep."* The **cost** it named is real and is now accepted — but only by
the jobs that opt in. The **benefit** was misjudged: it is not the resumption of one sweep, it is not
losing planned work and not being unable to quit.

### 6.1 A second protocol, not a wider one

`TaskJob` is unchanged. `PersistableTaskJob` extends it with `kind`, `validate()`, and the
`capture_state()` / `restore_state()` pair. **A job satisfying only `TaskJob` is legal** — it is simply
not saved — and `JobStatus.persistable` says so on every row, so a surface can mark what is about to be
lost rather than let it vanish at quit. That opt-out has to survive: a silent close depends on knowing
whether a prompt is owed. `JobStatus.kind` carries the kind beside it — `None` for a job not written down — so a
surface can pick out one family of rows, as the Pending Saves filter does (§8).

`capture_state()`/`restore_state()` rather than a payload property plus a `from_payload` classmethod:
the pair is symmetric, and it is the same pair §3.1's cursor already implies — so **in-session pause and
across-restart resume stay one concept** instead of becoming two. It costs the registry a factory per
kind, which is what the classmethod would have saved.

`capture_state()` is specified as **called only when the job is not running**, so it never reads state
that is mutating on the worker thread. The engine keeps the last state it captured, so a queue written
*while* a job runs still holds that job — as of the last moment it could safely be asked. **The one other
moment is the job's own checkpoint** (#736): a running job may hand its state over from its worker thread,
between two of its phases, where nothing in it is changing because the thread that changes it is the one
asking — it calls `JobControl.capture()`. The engine calls `capture_state()` there, keeps the state with the
progress of the same moment, and tells the listener that writes the queue (§1.1, §6.2). A job not written down
may call it too, and a job removed while it ran is neither asked nor announced. **`capture()` answers whether
the queue was written**, `True` also when nobody keeps the job on disk: a job about to make something a crash
must find named reads the answer and waits on a `False`, rather than go on unrecorded; one only marking a
phase change may ignore it. **Its enqueuer can ask the same for a job not yet running** -- `keep(serial)`, with
the same answer, and `False` also for a job no longer queued -- for a step it takes on the job's behalf before the job
runs: a move reserving its place as it is queued ([[mounts-and-storage#staged-move]], #744), which is made only once
the queue holding it is written.

**`kind` is a stable string, not a class path.** A class path bakes today's module layout into the
user's saved queue, and this repo has already moved its packages once (#157). `TaskJobRegistry` is the
indirection that turns a rename into a one-line map change instead of an unreadable file. It hands out
restored jobs through one call rather than a blank instance plus a separate restore, because a job that
has been built but not restored is an invalid object; an unknown kind answers `None`, matching
`PluginRegistry.resolve`'s house style rather than raising. Registration belongs to whoever owns the
job.

**The job class is the unit of responsibility** (§3.2, and it governs here too): how a job captures
itself, what that state holds, and how it picks up on reconstruction are one class's business. The
registry, the queue and the file know only `kind` and an opaque blob, and nothing in between inspects
one — the class that wrote a state is the class that reads it.

> [!NOTE]
> The constraint the old §6 warned about is genuine, and whoever writes the first persistable job pays
> it: the state may hold only what survives a round trip through JSON, and `kind` is a promise that
> cannot be casually renamed.

### 6.2 What is written, and when

**Everything persistable is written, including `done`, `failed` and `canceled`.** Since jobs leave only
when removed (§4.1), dropping the finished ones at quit would be exactly the implicit removal that rule
exists to prevent — and it would take the retryable failures with it. Each item carries `kind`, the
captured state, the label, the state it was in, and under `message` the reason it failed, what it waits for, or why it
paused itself (§3.5) — `JobStatus.message`, which was `error` until #497, and a file the build before wrote is still
read by that key. A pause's reason comes back only with the pause: work revived queued looks again at what stopped it.
Each item also carries its number and whose hold it is in (§3.6), its `uid`, and for a child its parent's (§3.7).

**Progress is written for a job that declares `resumes_where_it_stopped`, and only for that job.** Such
a job genuinely is as far along as its bar says, because whatever it needs to carry on is in the state
it captured. A job that starts over comes back at zero, because restoring a bar the first checkpoint is
about to reset would be a lie with a witness. Note that nothing here asks *how* a job resumes, only
whether it says it does.

**Written on structural change, never on progress.** Enqueue, remove, reorder, retry, state transitions, a
lowered number and a change of whose hold a row is in (#763, [[appendices.task-queue#priority]]), a running job's
checkpoint (below), shutdown — O(jobs), not O(work units), so a five thousand file
checksum sweep writes about twice rather than five thousand times. What is being avoided is **`fsync`
latency on the worker thread**, not SSD wear: the file is tens of KB and endurance is a non-issue, but an
atomic write is a durability barrier by design (~0.1–1 ms on SSD, 5–15 ms on spinning disk, worse on an
SMB mount) and the page cache cannot absorb it.

**A running job's checkpoint is a structural change too** (#736). Until it, a job was captured before it
ran and not again, so after a crash in the middle of a copy the file held the phase and journal from
before the copy began: the move resumed, met its own partial copy, did not find it in its journal and
refused it as *already exists*. A persistable job now hands its state over at **every phase change**,
and a move also **before it makes anything it will later claim as its own** -- its copy's folders, once,
and each file of a file record, whose files are few; with [[mounts-and-storage#staged-move]] its
reservation and its staged folder -- so whatever is on disk is in the file first, and a move resumed after
a crash adopts it and goes on. That is a handful of writes per job, O(phases) and a file set at most,
never O(work units).

**A step that changes the disk before the file can say so is written down as pending first.** A move has
two: its original stopping being a record -- for a staged copy, in the one step that promotes the copy to its
place ([[mounts-and-storage#staged-move]], #737) -- and a rename. Saved only afterward, a crash between the step and
the save leaves a file that reads as *before* over a disk that is *after* -- a move that fails as *no longer
exists*, or worse, a cancel that takes back a copy that is by then the only record. So the move says which
step it is about to take, has that saved, and takes it; restored with a step still pending, it reads off the
disk which side the crash fell on -- the record gone from where it was and present where it was going is
*taken* -- and goes on from there, finishing what a promote left half made. An end that does not answer leaves it
pending, and the move waits.

**A move does none of this unrecorded.** When the queue could not be written (§6.1), the move waits and tries
again, having made, written, detached or renamed nothing.

The file is **JSON in the app's own config folder** — `task-queue.json` in `rehuco-agent/` beside the
settings file, not loose in the organization folder every borco app shares (#361), written
through `borco_core.atomic_write_text`. Not `QSettings`, whose flat key space would spell an opaque job
state as `tasks/3/state/paths/7`. A corrupt or unreadable file logs and starts empty; it never blocks
startup.

### 6.3 What happens on the way back

**`validate()` runs before *every* start, not only after a restore.** One rule then covers both the
restored-resource-is-gone case and the deleted-while-queued one. A non-`None` return puts the job in
`failed` with that sentence as its message — not `waiting`: a refusal names something that will not pass by itself,
and a wait is what a run reports (§3.5) — and because a failed job is kept and
retryable (§4.1), the recovery is to fix the cause and press Retry.

**Unfinished jobs come back `paused`; finished ones keep their state.** So a restarted app comes up with
everything held, while a **newly added job runs immediately**, because eligibility is per-job and
nothing else is eligible. Which state unfinished work returns in is an argument rather than a decision
the engine makes, so a *resume tasks on restart* setting has somewhere to stand; likewise the load path
is a plain list the surface filters, not a sealed `queue.load_from(path)`. **A waiting job comes back waiting**, due at
once, whatever that argument says: a wait is not a hold, and the share it waited for may well answer now.

**An unknown `kind` is dropped with a logged warning and a count**, not an error: a queue file from a
newer build, or one naming a removed feature, must not stop the app starting. The same is true of a
record that is not shaped like one at all, since what arrives came off a disk anyone can edit.

**`restore` is refused on a queue that already holds jobs, or one that has been shut down.** It is a
startup operation; making it merge invites a subtler question about identity and order that nobody has
asked.

**A rebuilt job has no window to be handed anything, which is why the rename coordinator is
process-wide** ([#204](https://github.com/borco/rehuco/issues/204)). The registry's factory takes no
arguments by design — a job is rebuilt from its own saved state and nothing else — so a job that needs a
collaborator can only reach one that the *process* has. `DEFAULT_RENAME_COORDINATOR` is that, for the
same reason `DEFAULT_TASK_JOB_REGISTRY` is one: there is a single filesystem and a single answer to *is a
rename waiting*, and a job reading through a coordinator nobody renames through would hold a directory
open against the very rename it exists to stand aside for (§3.2, [#241](https://github.com/borco/rehuco/issues/241)).

**For the same reason a surface can reach the job behind a row** (#497). The surface that owns a kind of job — the
window, for saves — built the jobs it enqueued and holds them; one the queue rebuilt from disk it never saw.
`TaskQueue.job(serial)` hands it that object, so a restored save can be given newer data or read for its conflict
like one made this session.

### 6.4 The first jobs, and what they showed

[[[appendices.task-queue#first-jobs]]]

- [#204: feat: checksum actions — generate/verify from the app as task-queue jobs](https://github.com/borco/rehuco/issues/204)
- [#242: feat: periodic checksum sweep — verify a catalog recursively, skipping what was checked recently](https://github.com/borco/rehuco/issues/242)

`ChecksumJob` and its two subclasses are the first real clients, and they exercise the protocol exactly as
§3.2 predicted: they are **safely interruptible** (the record is written once, at the end, atomically, so a
stop leaves the previous one untouched) and they **start over** on resume — the *supported answer, not a
defect* the section describes.

One thing they needed that the engine deliberately does not provide: **a run's findings**. `JobControl`
carries progress and a running job's state (#736), never a result, and a status carries an outcome — so
the surface that *built* the job reads the report off it once it has finished, which is the same
discipline `capture_state` is under. The
engine stays free of a payload type it would have to know the shape of.

**A finished job can say what it found, in one line** (#457). A job that satisfies `ReportingTaskJob` has an
`outcome` -- a `JobOutcome(summary, clean)` -- which the engine reads once, when the job returns normally, and keeps
on the row as `JobStatus.summary`, saved and restored like the failure reason. It is still not a payload: a sentence a
row can show, so the Tasks dock and a document's banner say the same thing in the same words, while the per-file
findings stay on the job and in the log.

**A finish that is not clean is shown as one** (#712). `JobOutcome.clean` is *the user should look*: the record move
that left its original behind, the rebalance that left files, a verify with mismatches, a license refresh with a result
to look into. The engine keeps it on the row as `JobStatus.clean`, saved and restored beside the summary (a queue file
without it reads as clean), and when a job finishes with it false writes one WARNING, the task's label and its summary,
under the job's own scope -- so the log holds it with no document open and no dock visible. The dock draws such a row as
a warning, not a success: its own glyph, the warning color and *Done, needs a look*, the summary in the info cell. Where
the dock tells a failed row from a done one, it counts this row with the failed: *Clear failed jobs* and the *clear
failed tasks* restart setting take it, *Clear done jobs* and *clear done tasks* leave it.

**A job that failed or was canceled can say what it left behind** (#743). Such a job returns no outcome, so one
satisfying `LeavingTaskJob` -- a protocol of its own -- is asked instead: `left_behind` is one line, empty when nothing
stayed, and `watch_left` is told when that line changes, since a move takes its copy back on a thread of its own after
its row ended. The line becomes the row's summary and makes it not clean. A canceled row that is not clean is drawn as
the done one is, as *Canceled, needs a look*, and is counted and cleared with the failed rows.

`SweepChecksumsJob` (#242) is the third, and it is what §3.1 was written for — **a job whose cursor is its
own output**. It keeps nothing at all: re-entering `run` walks the folder again and skips every resource the
last pass finished, because that pass wrote each record's dates as it went. Two things fell out of building
it that were not obvious in the abstract:

- **`resumes_where_it_stopped` had to become a property.** It is true with a staleness window and false
  without one, since a window of zero leaves nothing fresh and the sweep genuinely starts over. The bit
  exists so a surface can say what pausing costs; one that claimed the work was kept at exactly the setting
  where pausing is expensive would be worse than not having it.
- **The sweep counts a different unit.** `JobControl.report` is unit-free (§5), and this is the client that
  proves it was right to be: a catalog's byte total is not knowable without `stat`-ing everything first, so
  the sweep reports resources against resources while its own per-resource verifies count bytes. Nothing in
  the engine had to change — but leaving the numbers *undeclared* was the gap
  [#248](https://github.com/borco/rehuco/issues/248) closed: the row's label was the only thing telling a
  reader which of the two it was looking at, and a delegate given `3/5` cannot know. Each of these jobs now
  declares its `progress_unit`, which is the smallest thing that had to cross (§3.2).

## 7. Teardown is a courtesy with a deadline

[[[appendices.task-queue#teardown]]]

Shutting the queue down **stops the engine, not the work**: it joins the workers with a timeout and leaves every
job in the state it stands in. Shutdown is terminal: a queue that has been shut down refuses further work rather
than accepting jobs that will never run. Nothing has to be released first — §3.1 means no job is ever parked waiting
on the queue, so a queued, paused or waiting job is simply unfinished work, and comes back as it was (§6). A job
still running, one that ignored the pause, is asked to pause again rather than canceled, so it keeps what it needs
to carry on.

**Until #497 shutdown canceled everything**, and that was the bug it was written to avoid: the exit sequence wrote
the queue down, then the shutdown canceled each unfinished job, and the queue file — still listening — wrote the
cancelations over it. A save waiting for its share came back canceled, no longer the record's saved state
([[sync#unlanded-save]]). Canceling is the user's verb, never the quit's.

The app must be closeable without anyone having to remember what they had planned, so
the exit sequence is *pause, wait, save, shut down*: `pause()` asks every unfinished job to stop — a waiting one
excepted, which is written down waiting (§3.5) —
`wait_until_idle()` waits for the running one to unwind to `paused` — at which point it has kept
whatever it needs to carry on — and only then is there a queue worth writing down. Waiting is a
separate call rather than part of `pause()` because pausing from a dock must never block the thread
drawing the dock; where the waiting happens is the caller's decision. `wait_until_idle` **reports**
rather than hangs, so a job ignoring its checkpoints leaves the caller to choose between saving what it
has and waiting longer.

> [!NOTE]
> The *save* in that sequence is §6: the engine hands over what to write, and the surface that owns the
> file writes it.

**A quit asks while a job runs** (#770), and when quitting would lose work (§8): *Finish and Quit*, the default and
shown while a job runs; *Finish All and Quit*, shown while a queued job could still start; *Quit*, the exit sequence
above at once; *Cancel*, which changes nothing. A queue of waiting rows only asks nothing, since they are written down
waiting.

**The two Finishes schedule the quit as a row of its own in Tasks**, *Quit rehuco*, which runs in a lane of its own and
names what it waits for. *Finish and Quit* waits for the jobs running at the click and turns `autostart` off, so no
other job starts (§3); *Finish All and Quit* waits for every job, those queued meanwhile and children included. A job
ends however it ends — done, failed, canceled, paused or waiting — since a quit that waited for a retry might never
come; a queued child counts while its parent is still to run. The app stays usable meanwhile. The row is the quit's
handle: cleared or canceled, the quit is called off and jobs start again; paused, jobs start until it is resumed. It
is never written down, since a quit restored at the next launch would quit that launch. A second close asks again: a
Finish retargets the one row — *Finish and Quit* after *Finish All* waits for the running jobs only, and a paused row
runs again — *Quit* takes the row away and quits, and *Cancel* keeps it. While starts are held every running job is
waited for, named or not: one started while the row was paused cannot be held back any more. **A save starts all the
same** (`always_starts`, which its status carries), and the quit waits for it, named or not, or a Save made while the
quit waits would sit behind the hold for good, its *Saving…* never ending. The mark is given as a save is queued and
is never written down, so a save left pending by an earlier session has none: saved again while a quit holds starts,
its row goes back in line and stays there until the quit is over or called off. Nothing is lost by it, since the row
is written down with the queue.

**The row looks when the queue says a row changed**, never on a timer: it listens to the queue while it runs, and
wakes for a job accepted, started, ended or removed, for its own retargeting, and for a pause or a cancel.

**Once its wait is over, a countdown asks, and no job is started while it is shown**: the row's last look and its
hold on starts are one step under the queue's lock (`hold_starts_if`), so no job starts between them, and a row
already cleared holds nothing. One job may still run under it: a save that was waiting for its share counted as
ended, and tries again by itself when its wait is over. **The row runs on under the countdown**, and ends as it is
answered. A Finish answered after the row's wait was over — the last job ended while a second close's question was
open — retargets it all the same: each retarget is a new round, the row waits again, and what it said of an earlier
round is passed over. Starts are set before the row is retargeted, since the row looks at the queue as soon as it is
woken. **The countdown is modal over the whole app**, a torn-out document or Tasks window included, so nothing is
saved, started or cleared under it, and it is the quit's only handle while it is shown. *rehuco quits in 60 s*, with
Quit (the default) and Cancel. Quit, the end of the count, or a close while it counts, closes the app through the same
guards, asking about documents only if one was edited meanwhile and never about the tasks again; Cancel, Escape or
closing the countdown's window calls the quit off. A countdown taken away by such a close stops counting at once, so
it never answers from behind the close's own questions. A row due while a close's questions are open counts down once
they are answered.

The worker is also a **daemon** thread, and that is what actually guarantees the process exits: a job
that ignores its checkpoints cannot be joined, so the wait is the chance a cooperative job gets to close
what it opened, not the mechanism that lets the app quit. A job outliving the wait is logged as a
warning rather than waited on forever — the failure this exists to prevent is a window that will not
close, and a log line is a better answer to *"why did quitting take a moment"* than a hang.

## 8. The dock is a pure view, and re-snapshots rather than replays

[[[appendices.task-queue#dock]]]

- [#202: feat: task queue dock — the visible queue, its context menu, and per-job controls](https://github.com/borco/rehuco/issues/202)

`rehuco_agent.tasks.TaskQueueModel`/`TaskQueueWidget` are what a reader sees; every decision here is
about *drawing* the engine's state, never about deciding it. No control here changes its own state —
each calls into the queue and waits for the engine to say what happened.

**The observer re-snapshots rather than replays** (§1.1). The engine's five listener methods all
collapse to *something changed*; on the next GUI-thread turn, the model takes a fresh `queue.jobs()` and
diffs it against what it is holding. Per-serial last-wins coalescing — the cheap way to replay — is
unsound the moment a reorder or removal interleaves with an update, and keeping it correct needs an
ordered op-log that coalesces almost nothing. Re-snapshotting is correct by construction: the model is
always exactly the queue at a recent instant. Removals and insertions are drawn as row operations, so a
bulk enqueue of thousands of jobs costs one insertion rather than one per row; an actual reorder — rare,
and only ever from an explicit Top/Up/Down/Bottom click, never from progress — is a full model reset,
trading its row-level animation for a diff that cannot be gotten subtly wrong.

**Marshaling is a nested `Marshaler(QObject)` with one payload-free signal on an explicit
`QueuedConnection`**, the same shape `LogBridge` uses for records. Explicit-queued is load-bearing: a
control clicked on the GUI thread re-enters a listener method synchronously and must still take the
queued path, which is what makes "the view follows the engine, not its own optimistic guess" mechanical
rather than a discipline someone has to remember.

**Reorder is buttons only, no drag-and-drop.** Qt's internal-move drag-and-drop needs the *model* to
perform the move, contradicting a pure view; the engine clamps an out-of-range move, so a drop would
visibly spring back; and buttons are the only usable gesture at thousands of rows.

**The dock is a nested dock shell, and carries the selected job's log.** Like a document dock
([[plugins#dock-shell]]), the Tasks dock hosts its own dock manager: the queue table in one sub-dock and a **Log**
sub-dock beside it — the same log widget the window and every document host
([[appendices.logging#surfaces]]), attached to the scope of whichever row is selected (§5) and to nothing when none
is. Selecting a job is how its records are reached from here; a job that logged nothing shows an empty surface, which
is the truth about it. The sub-dock is hidden by default and stays hidden until asked, so the table alone is what a
reader who only wants progress sees.

**The third column is `Info`, and each job decides how its own progress reads there**
([#248](https://github.com/borco/rehuco/issues/248)). Core declares the unit (§3.2) and the agent holds a
renderer per unit — humanized bytes for a checksum run, `12 / 40 resources` for a sweep — so the cell can
hold a byte count, a resource count, a failure reason, or nothing at all. *Progress* named one of those
four, which is why the column is not called that; *Notes* was the alternative and reads as something a
user wrote, where this is machine-reported. A unit no renderer is registered for falls back to the bare
`done/total`, because a job declaring one this build never heard of still has honest figures.

**A move's Info cell names its step, its speed and the time left** (#738, #742): *Copying, 3.0G / 8.2G,
12.4 MB/s, 3m* beside the bar, from three fields its status carries -- the step (checking the original,
copying, checking the copy, removing the original), a smoothed rate and an estimate, each restarted
per step, so the two checks get them as well as the copy. The time left is rounded up and reads `42s`, `3m`,
`1h 20m` or `2h`; whatever there is nothing to say of is left out. The row's tooltip has the line whole. The
rate counts bytes actually read or written: a file skipped on resume advances the bar and not the speed. The path row's
task-state button shows the same line in its tooltip ([[plugins#tutorial-plugin]]). A rename that is
checked after it names that check *checking the moved record*, having no copy, and the rename itself names no step. The
rate and the time left are given only while the job runs; the step stays on a row that paused, waits or failed, and
goes once it is done or canceled. None of the three is written to the queue file, so a restored row names its step
when it runs again.

**A move's bar never comes and goes** (#742, the owner's word). Each step starts over with no total yet, and removing
the original counts nothing at all, so a bar that followed the fraction would blink at every step. Once a move runs, or
names the step it stopped in, its groove is drawn, empty while there is no fraction, and only the cell's width decides
whether it shows; a failure's reason or a wait's still takes the whole cell (below). The line has a fixed 370px slot,
whatever the step, and starts at its left edge, so a speed that appears or goes moves neither the bar nor the step's
name.

**Two things draw an empty cell, and a zero is neither of them.** A job that declares no unit never had
a figure to show; and a job that *counted nothing and had nothing to count* — a verify whose files were
all checked recently, a sweep over a folder holding no resources — reports `(0, 0)` honestly, where
`0B` would read as *this ran and moved zero bytes* rather than *there was nothing here to do*. What such
a run established is the log's to say (`"nothing to check"`), not a table cell's. A zero against a
**real** total is not this case and still draws: `0 / 40 resources` is a job with forty resources ahead
of it, which is worth a reader's attention.

**The bar and its figure sit side by side, never on top of each other.** The figure keeps a fixed
100px slot (a move's line its own, above) at the cell's right edge, right-aligned so two rows' numbers line up,
and the bar takes what is left. Text centered *on* a bar was tried first and is worse than either half suggests: the
color that reads over the filled part is the wrong one over the empty part, so one end always loses its text — and
no single pen fixes it, because the surface under the text moves as the job runs. Two areas, each with
one background, is the whole fix. It is also where DownThemAll ends up from the other direction: its bar
has a column and its figures have columns of their own, and nothing is ever written over the bar. The
slot is fixed rather than fitted to the text so a running row's digits do not walk left and right as
they change; the largest catalogs' resource counts are the one figure that elides. Every text in the column is
elided to its cell, and none of it counts in the column's width.

**The bar is drawn by this delegate, not by the style.** `CE_ProgressBar` draws a groove that is opaque
under some styles — Fusion fills the whole cell with one — so it covered the selection fill and state
tint #251 had just painted, and it fills the cell's full height, which is what forced the figure on top
of it in the first place. A rounded groove at the row's ink and a chunk in the **state's own color** —
the same value that tints the row and colors the status glyph — costs twenty lines and buys a cell whose
every pixel this delegate decided, identical on all three platforms. It is the same rule as #251's,
applied to the one cell that had escaped it: **this table paints its own background, and a style-drawn
box over the top is not a cell this table controls.**

**The state column is icons, no words.** Ten glyphs cover every reading it ever had — the seven states,
plus *pausing* and *canceling* for a job that has been asked to stop and has not reached its checkpoint
(§3.3), and a warning triangle for a done job that left something to act on (#712). Each takes the state's own
color, so a row and its glyph are one signal seen twice; `PAUSED`, which #251 leaves untinted, draws in the row's own
ink for the same reason it draws no tint. `WAITING` shares the queued color — both mean *will run by itself* — and
draws a raised hand rather than a second hourglass, because waiting for its turn and waiting for something outside the
app must not read as one at a glance. Losing the
words is what lets the column shrink to the width of its own header and gives the eye something to scan
a long queue by, and the sentence is not gone: `state_text` still writes it, the model still answers it
as the display role, and it leads the row's tooltip — which is what an icon-only cell owes a reader who
has not learned the glyphs yet.

**A failed job's reason draws in that column too**, elided, with the full string as the row's tooltip —
it carries nothing useful for a failed row, and a fourth column would be blank on nearly every row. A waiting job's
message — what it waits for — draws there the same way.
`done > total` clamps the bar to full while the numbers underneath still disagree, since the engine
clamps nothing.

**There is no busy bar, and that is a reversal.** Until #248 a `total` of `None` or `0` drew
`QStyleOptionProgressBar` with `maximum = 0`, on the reasoning that an honest *indeterminate* beats a bar
stalled at either extreme. That was right about the alternatives and wrong about the medium: Qt's busy
indicator is an **animation**, and a delegate repaints only when its row's data changes, so it never runs
and the cell paints as garbage. A bar is drawn only where there is a fraction to draw, but for a move's, drawn empty
(above); every other case is text, or nothing. This is recorded rather than merely deleted so the next reader does not
restore it.

**No force-start**, matching §3.3: the queue runs exactly one job at a time per chain, so its order already is
the answer to *what runs next*. Resuming a multi-selection schedules them all and the topmost starts; to run
a specific job now, move it to the top and resume it. With priorities (§3.6) that holds among the jobs of one
number.

**Pausing informs, it never blocks.** The dock reads one bit — `JobStatus.resumes_where_it_stopped` —
and knows nothing about *how* any job resumes; that is the job class's own business (§3.2). A row that
does not resume where it stopped says so on its tooltip and on the Pause action. Starting over is
*wasteful, not wrong*, so there is no prompt: pausing destroys time, not data, and a modal on every pause
of a cheap job would be worse than the thing it warns about. Cancel prompts, and so does a Clear over a
row still holding a partial copy (#634), each once per batch rather than once per row.

**Resume is offered for a paused job, and for a running job with a stop pending.** `resume_job` answers
whether the stop was still retractable, so Cancel-then-Resume is a recoverable mis-click while the job
has not yet looked at the request. A `False` answer is not shown as a failure — the row simply carries on
to its real outcome, no prompt and no optimistic redraw. It is offered for a waiting job too, and reads **Try Now**
when everything it would act on is waiting: a waiting job was never held, so *resuming* it would read as undoing a
pause nobody asked for. Pause and Cancel are offered for a waiting job as for a queued one; pausing it is how a reader
stops a save retrying by itself. **Cancel is disabled on a row whose job is not cancelable** (`JobStatus.cancelable`,
§3, #742), a move past its point of no return, and a multi-selection's Cancel skips such a row, as it does a finished
one, one that passed the point while its partial copy's place was asked for included: the question counts only the rows
it will cancel. A save that has not landed still goes to its owner, to be dropped ([[sync#unlanded-save]]).

**Saves have a filter and two actions of their own** (#497, [[sync#pending-saves]]). The **Pending Saves** toggle
narrows the table to the save rows — picked out by `JobStatus.kind` (§6.1) — that are neither done nor canceled, and a
saved layout keeps it. **Inspect Save**, on one failed or waiting save, and **Discard Save…**, on any that have not
landed, only say which rows were asked for: what a save carries is a document's edits, which are the document's to
show or drop, so the window acts on them. The status bar's *N pending saves*, hidden at zero, opens the dock with the
toggle on.

**A failure is told whether or not its document is open** (#633). The status bar's *N tasks need a look*, beside the
pending saves and hidden at zero, counts the rows that failed, or ended done or canceled and need a look (#712, #743), a
save left out since the pending-saves count already holds a failed one. It is counted off the rows, so it goes when they
do (Retry, Clear) and returns after a restart with them; it never pops up, and it stands beside a document's banner,
which says the same where the document is open. A click opens the dock with the **Needs a Look** toggle on, which
narrows the table to those rows as Pending Saves does to its own; the two toggles are exclusive, and a saved layout
keeps either. A record's move ending is heard app-wide as well: the record is read again where its job says it now is
(`MoveLandings`), however the move ended, so a stray record that landed joins the catalog with no document open.

**A move's menu leads with its places** (#712), behind their own separator. Over one move row, **Show Rehu** opens the
record where it is now — the original until the move detaches it, then the copy — and **Show Move Source in Explorer**
and **Show Move Destination in Explorer** (*Finder* on macOS, *file manager* elsewhere) reveal where it came from and
where it goes. Once the record moved, the destination is where the record is now, a finished move's included: a
bucket split or a rename may have taken it on from the place the move named. Once the original is removed, Show Move
Source reveals the folder that held it. A place the job cannot name, its root unmapped, leaves its entry disabled.
**Retry is offered on a done row that is not clean** as on a failed one, unless its job is not retryable (#743,
[[appendices.task-queue#kept]]): the job decides what running it again does, and a move removes only what its cleanup
left ([[mounts-and-storage#safe-move-rename]]).

**A job is reached from outside the dock by its serial** (#741), as a record's path row does for its move
([[plugins#tutorial-plugin]]). Revealing it opens the dock in front, selects its row and scrolls to it: a toggle that
hides the row is unchecked, one that shows it stays, and a maximized Log gives the table back. **Its menu can be shown
elsewhere too**: **Show in Tasks**, the default entry, which reveals it, then Pause, Resume or *Try Now*, Cancel, Retry
and Clear job, and a move's two *Show Move* entries. One rule enables them here and there, Cancel and Clear ask what
they ask in the dock, and neither the dock's selection nor whether it is open changes. The job goes on while the menu
is open, so an entry that no longer applies once chosen does nothing.

**The bulk clears are the dock's own sweeps, not an engine feature.** #237 deleted `clear_finished()`
because deciding *which* jobs a sweep drops is a view's business: *Clear done jobs*, *Clear failed
jobs* and *Clear all finished jobs* filter `queue.jobs()` and call `queue.remove(*serials)`. **Clear removes
finished rows only** (#634), but for the children of a parent (§3.7): an unfinished job leaves by Cancel,
which asks what it asks, so *Clear* is off over a selection holding one and *Clear all finished jobs*
leaves it. There is no *clear canceled jobs on restart* — a
canceled job was stopped on purpose and is the one most likely to be retried, and *Clear all finished jobs* already
covers a clean slate.

**Three restart-time settings, all off by default** (`Settings > Tasks`, `TasksSettings`): *clear done
tasks*, *clear failed tasks*, and *resume tasks*. The two clears are **applied at load, before
`restore()`** — a setting turned on after the app was last closed is honored on the very next start
rather than the one after, since deciding at quit would make the checkbox appear not to work until the
second restart, and the dropped jobs never enter the queue at all, so there is no `jobs_removed` churn
and no flash of rows vanishing as the window opens. *Resume tasks on restart* decides which of the two
legal restored states (§6.3) unfinished work comes back in: `queued`, so the topmost starts immediately,
or the default `paused`. A waiting job is not unfinished work in this sense: it comes back waiting either way.

**The bulk pair mirrors its own calls, not `queue.paused`.** That property is a *derived convenience*
meaning **every** unfinished job is held (§3.3), so one job paused beside one still running makes it
`False` — and gating Resume All on it would disable a resume the engine would happily perform. Each
control therefore reads the predicate its own call uses: Pause All is offered while any unfinished job
but a waiting one has not been asked, Resume All while any job is paused or pausing.

**Closing the app runs the exit sequence from §7** — `pause()`, `wait_until_idle()`, the store's `save()`,
the model's `detach()`, then `shutdown()` — before the outer dock layout is captured, so a floating queue
dock's visibility is never written mid-teardown. The observer detaches *before* `shutdown()`: shutdown asks a job
still running to pause, which emits `job_updated`, and that would otherwise schedule a wake-up whose dispatch runs
against a model whose widget is already being torn down.

**Quitting is silent unless it would actually cost something.** If every unfinished job is
`safely_interruptible` *and* `persistable`, the queue is written and the app quits with no prompt — being
asked every time is exactly the friction persistence exists to remove. A prompt appears only for the two
ways work is genuinely lost, each read off the job's own declaration: one that cannot be stopped
part-way without leaving something behind, and one that is not saved and so is dropped rather than
restored — which is what `JobStatus.persistable` is on every row for (§6.1). That question is folded into the one
a quit asks while a job runs (§7, #770), so a close never asks twice. Waiting for the work is offered there, never as
a modal blocking on an unbounded disk walk: the window stays usable, and the wait is a row in this dock that can be
cleared.

**Out of scope, filed separately:** a status-bar indicator for the queue running while the dock is
hidden ([#239](https://github.com/borco/rehuco/issues/239)) — it needs an `addPermanentWidget` seam this
dock does not have and no existing precedent to follow.

**A rename is never refused because a job is running** ([#241](https://github.com/borco/rehuco/issues/241)).
[#240](https://github.com/borco/rehuco/issues/240) briefly locked the location editor while an unfinished
job's `source` sat among the paths a rename would move; on a deep sweep that is minutes to hours of not
being able to rename a folder, and with several people using the app potentially never. It is reversed
rather than tuned: jobs cooperate with a rename instead of blocking it, which is #241's whole subject.
Scheduling the rename as a job that runs once the scan releases is the same failure in a different shape
and is rejected for the same reason.
