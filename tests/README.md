# Tests

Run from the `stock-management-2000` folder:

    py -m pip install pytest httpx      (once)
    py -m pytest

Every test starts from a brand-new, empty database in a temp folder: your
`data\stock.db` is never touched. `conftest.py` creates a small world through
the API (company OWN with warehouses W1 Dublin / W2 Belfast, supplier SUP,
carrier CAR, customers CUS / EUC, parts P100 / P200 / P300), and each test in
`test_flows.py` plays one scenario on top of it.

## Adding a scenario

Write it in plain words, e.g.

    I receive 10 x P100 at 10.00 (coefficient 1.2), sell 4 at 20.00,
    the customer brings 1 back damaged, freight of 10 arrives afterwards.
    -> stock, average cost, delivery margin and invoice should be ...

and it becomes one `test_...` function here. `py -m pytest` must pass before
any update goes onto the real database.
