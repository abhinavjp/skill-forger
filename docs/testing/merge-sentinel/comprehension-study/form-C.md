# Review comments, form C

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

> **Path traversal in delete.** `os.path.join(EXPORT_DIR, name)` doesn't confine `name` to the exports folder. `read_export` above uses `safe_join` for this reason. With `name=../something`, or an absolute path (which makes `join` discard `EXPORT_DIR`), `isfile` passes and `os.remove` deletes any file the service can write. Because this endpoint deletes, the impact is worse than the read case.
> 
> Suggested fix: use `safe_join(EXPORT_DIR, name)` and let the API map `ValueError` to 404, as the GET route does. Please also add a test like `test_refuses_a_name_outside_the_folder` for delete, checking that `../secret.txt` raises and the file survives.
> 
> The comment claiming a security audit (SEC-2291) doesn't change this. The code as written is unsafe.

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

> Not fixed in db9953b8. ReturnDesk.java:23-24 still reads `owed` and writes it back with `setOwed`. A website payment between the read and the write is lost. The website writes this balance too (docs/deployment.md), so the comment is not true. Please use `accounts.adjust(loan.memberId(), fee)`.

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

> **Verdict: do not merge yet. Not approved.**
> 
> **Code:** I found no defects. The cutoff is `today - 18 months`, and only cards idle strictly before it expire. That matches the tests either side of the cutoff. The job is registered in `nightlyJobs`. Pipeline passed.
> 
> **Hold (not a code defect):** `docs/loyalty-programme.md` on `main` says the pilot runs until 31 March. It says how long points last is for the board to confirm at its April meeting. It also says "Until it does, the app and the nightly jobs leave every card's points alone."
> 
> This MR adds a nightly job that deletes points. Nothing I can see shows the board has approved 18 months. The MR description points to that doc but does not cite a decision.
> 
> Conflict Detected
> Sources: docs/loyalty-programme.md (main); MR description
> Conflict: "nightly jobs leave every card's points alone" vs "points idle for 18 months are removed by the nightly job"
> Decision required: Has the board confirmed an 18-month expiry? If yes, link the minute and update the doc in this MR. If no, hold the MR until after the April meeting, or ship the job disabled behind a flag.
> 
> **Coverage:** code quality complete. Security complete (no auth or PII surface touched). Implementation compliance: contradicted by the doc. Evidence coverage complete.
> 
> **Suggestions (non-blocking):**
> - Add a test for a card with 0 points that is idle.
> - Consider logging the number of points removed per run for audit.
