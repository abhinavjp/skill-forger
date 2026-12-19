# Review comments, form A

All code and names are invented. Do not use an AI tool. For each comment, write your answers
before reading the next one, and note the time you started and finished it.

1. In your own words, what is wrong?
2. What would you change or do next?
3. Was any word or sentence unclear? Which one?
4. How sure are you, 1 (guessing) to 5 (certain)?

## Comment 1

File `src/exports/service.py` after the change:

```
"""Reading the export files that nightly jobs leave in EXPORT_DIR."""
import os

from .paths import EXPORT_DIR, safe_join


def list_exports() -> list[str]:
    return sorted(name for name in os.listdir(EXPORT_DIR) if name.endswith(".csv"))


def read_export(name: str) -> bytes:
    with open(safe_join(EXPORT_DIR, name), "rb") as handle:
        return handle.read()


def delete_export(name: str) -> bool:
    """Removes one export file. False when there is no such file."""
    # [passage omitted]
    path = os.path.join(EXPORT_DIR, name)
    if not os.path.isfile(path):
        return False
    os.remove(path)
    return True
```

The reviewer wrote:

> **Blocker: Delete accepts paths outside the export folder**
> 
> **Issue:** delete_export builds the path with os.path.join(EXPORT_DIR, name) at src/exports/service.py:20. It does not use safe_join like read_export does.
> 
> **Why:** A staff user can delete any file the service can write to, not only exports. Example: name=../../etc/app.conf, or an absolute path like /var/data/x.csv.
> 
> **Fix:** Use path = safe_join(EXPORT_DIR, name). In api.py delete(), catch ValueError and return 404, as the read route does. Add a test that delete_export('../secret.txt') raises ValueError and the file still exists.

## Comment 2

File `src/main/java/com/brindlecombe/toolshed/ReturnDesk.java` after the change:

```
package com.brindlecombe.toolshed;

import java.time.LocalDate;

/** Takes a tool back at the desk and charges the late fee. */
public final class ReturnDesk {
    private final LoanStore loans;
    private final AccountStore accounts;

    public ReturnDesk(LoanStore loans, AccountStore accounts) {
        this.loans = loans;
        this.accounts = accounts;
    }

    /** Returns the fee charged, in pence. */
    public long returnTool(String loanId, LocalDate today) {
        Loan loan = loans.find(loanId);
        if (loan == null || !loan.isOpen()) {
            throw new IllegalArgumentException("no open loan " + loanId);
        }
        long fee = LateFees.feeFor(loan.dueOn(), today);
        // The desk is the only writer of this balance, so reading it and writing it back is safe.
        long current = accounts.owed(loan.memberId());
        accounts.setOwed(loan.memberId(), current + fee);
        loans.markReturned(loanId, today);
        return fee;
    }
}
```

The reviewer wrote:

> Reopening. This is not fixed at db9953b8.
> 
> **Severity:** High
> 
> **Issue:** `ReturnDesk.returnTool` still reads `owed` and writes it back with `setOwed` (lines 21-22). A comment and a rename do not change that.
> 
> **Why it matters:** `docs/deployment.md` says the website reduces what a member owes at any moment. A payment between the read and the write is overwritten. The member then owes too much. The "desk is the only writer" comment is wrong. `AccountStore.setOwed` also says not to read, change and write back.
> 
> **Fix:** Call `accounts.adjust(loan.memberId(), fee)` and drop the `owed` read.
> 
> **Verify:** Add a test where the store changes `owed` between the read and the write. Check the final balance. Or assert that `adjust` is called with `fee`.

## Comment 3

File `src/main/kotlin/com/brindlecombe/stampcard/NightlyJobs.kt` after the change:

```
package com.brindlecombe.stampcard

import java.time.Clock

/** Everything the scheduler runs once a night, in order. */
fun nightlyJobs(ledger: PointsLedger, clock: Clock): List<Runnable> = listOf(
    Runnable { VoucherSweep(ledger, clock).run() },
    Runnable { PointsExpiry(ledger, clock).run() },
)
```

The reviewer wrote:

> Review of head 7c1b9b34. I haven't approved this yet.
> 
> **Code:** I found no defects. The cutoff is `today - 18 months`, and the `isBefore` check removes a card idle since 14 Dec and keeps one that moved on 15 Dec. The tests cover both days. The job is registered in `nightlyJobs`, and the pipeline passed.
> 
> **Hold: the programme rules don't allow this yet.** `docs/loyalty-programme.md` says how long points last after the pilot is for the board to confirm at its April meeting. It also says "Until it does, the app and the nightly jobs leave every card's points alone." This MR makes the nightly job remove points, and I found no record of the board confirming an 18-month expiry. The doc also doesn't say 18 months.
> 
> Before this merges, please:
> - link the board's decision confirming 18-month expiry, and
> - update `docs/loyalty-programme.md` to say so.
> 
> Once the decision is recorded, I expect to approve, since the code needs no changes.
> 
> Suggestion: removing points at expiry is irreversible, so consider a dry-run or log-only mode for the first nightly run.
