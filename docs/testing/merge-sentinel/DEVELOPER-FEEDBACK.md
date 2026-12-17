# Developer feedback pack (pending: no developer has answered it yet)

Give this to 3–5 developers who have not seen Merge Sentinel. All code and names
are invented. They answer without using an AI tool. Ten minutes is enough.

For every item, ask:

1. In your own words, what is wrong?
2. What would you do next?
3. Was any word or sentence unclear? Which one?

## 1

**High: A retried payment is charged twice**

**Issue:** `ChargeJob` creates a new request id on every retry.

**Why:** The payment service treats each new id as a new charge, so a timeout followed by a retry charges the customer twice.

**Fix:** Create the request id once, save it with the job, and reuse it on retries.

## 2

**Medium: Empty date filter returns no rows**

**Issue:** When `from` is missing, the query compares `created_at >= NULL`.

**Why:** That comparison is never true, so the report page is empty by default.

**Fix:** Add the date condition only when `from` has a value.

## 3

**Question: Which unit does the sensor send?**

**Issue:** The new parser reads `limit` as a percentage. The vendor document for this version is not in the repository.

**Why:** If the value is in kilowatts, the site can draw more power than it is allowed.

**Fix:** Ask the vendor for the unit, then add it to `docs/interface.md` and a test.

## 4

**Holds**

- Merge after platform/pricing!18. Why: this change calls `quote_v2`, which only exists there. To clear: merge platform/pricing!18 first.
- One approval is missing. Why: the project requires two. To clear: get a second approval.

## 5

**Code review: approve with mandatory changes** (head 3f9a11c2)

**Merge: held**

**Delivery: held**

**Not blocking**

- The helper could be renamed: the name is unclear but the behaviour is correct.

Extra question for this item: may this change be merged today? Why or why not?

## Scoring

An item passes when the developer states the problem and the next step correctly
without help. Record every unclear word. Do not argue with the answer: change the
wording the skill produces.
