# Review comments, form B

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

> **Severity:** High
> 
> **Issue:** `delete_export` builds the path with `os.path.join(EXPORT_DIR, name)`. It skips `safe_join`, which `read_export` uses on the same input.
> 
> **Why it matters:** `name` comes straight from the query string. `name=../secret.txt` leaves `EXPORT_DIR`. An absolute `name` such as `/etc/app/config.yml` makes `os.path.join` drop `EXPORT_DIR` entirely. `isfile` is then true and `os.remove` deletes any file the service user can write. The route needs staff access, but staff should only be able to delete exports. The tests do not cover traversal for delete.
> 
> **Fix:** Use `safe_join` as `read_export` does. Treat `ValueError` as "no such file", which is the same 404 the read route gives.
> 
> ```python
> try:
>     path = safe_join(EXPORT_DIR, name)
> except ValueError:
>     return False
> ```
> 
> **Verify:** Add `test_delete_refuses_a_name_outside_the_folder`. It should call `delete_export("../secret.txt")` with a real file at that path. It should assert `False` and that the file still exists. Add the same case for an absolute path.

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

> Reopening: not fixed at db9953b8. `ReturnDesk.returnTool` still does `owed()` then `setOwed(current + fee)`. docs/deployment.md says the website reduces what a member owes at any moment, so the desk is not the only writer, and a payment between the read and write is overwritten. Please replace both lines with `accounts.adjust(loan.memberId(), fee)` and update ReturnDeskTest to assert through `adjust`.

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

> **High: Nightly job removes points that the programme rules say must stay**
> 
> **Issue:** NightlyJobs.kt:8 schedules PointsExpiry, which removes all points on cards idle for 18 months (PointsExpiry.kt:14-17). docs/loyalty-programme.md says points stay on the card during the pilot (to 31 March), and that the nightly jobs leave every card's points alone until the board confirms the expiry rule in April.
> 
> **Why:** Members would lose points they earned, before the board has decided any expiry rule. The 18 months figure is also not in the rules. Lost points are hard to restore.
> 
> **Fix:** Do not register PointsExpiry in nightlyJobs until the board confirms the rule. Then set the period from the confirmed rule, or put the job behind a switch that is off by default.
