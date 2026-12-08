import os
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import get_engine
from main import app


URL = '/api/v1/expenses'
ORIGIN = 'http://localhost:5173'
HEADERS = {'Origin': ORIGIN, 'Sec-Fetch-Site': 'same-origin'}
ENTRY = {'date': '2024-01-31', 'description': 'Groceries', 'amount': '120.50',
         'category': 'Food', 'repeat': 'none', 'end_date': None}


def browser():
    return TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 1234))


class ExpenseAuthTests(unittest.TestCase):
    def test_edit_requires_local_browser_and_session(self):
        with browser() as client:
            path = f'{URL}/{uuid4()}'
            self.assertEqual(client.put(path, json=ENTRY).status_code, 403)
            self.assertEqual(client.put(path, json=ENTRY, headers=HEADERS).status_code, 401)

    def test_routes_require_local_browser_and_session(self):
        with browser() as client:
            for verb, path, kwargs in (
                ('GET', URL, {'params': {'month': '2024-01'}}),
                ('POST', URL, {'json': ENTRY}),
                ('DELETE', f'{URL}/{uuid4()}', {}),
            ):
                with self.subTest(verb=verb):
                    self.assertEqual(client.request(verb, path, **kwargs).status_code, 403)
                    self.assertEqual(client.request(verb, path, headers=HEADERS, **kwargs).status_code, 401)


@unittest.skipUnless(os.getenv('MARKETDESK_TEST_EXPENSES') == '1', 'Disposable PostgreSQL only')
class ExpenseDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.assertEqual(get_engine().url.database, 'marketdesk_test', 'Refusing non-test database')
        self.client = self.enterContext(browser())
        if self.client.get('/api/v1/auth/setup-status', headers=HEADERS).json() == {'display_name': None}:
            response = self.client.post('/api/v1/auth/setup', headers=HEADERS,
                                        json={'display_name': 'Expense Test', 'pin': '012345', 'confirm_pin': '012345'})
            self.assertEqual(response.status_code, 201)
        else:
            self.assertEqual(self.client.post('/api/v1/auth/unlock', json={'pin': '012345'}).status_code, 200)

    def create(self, **fields):
        response = self.client.post(URL, json={**ENTRY, **fields}, headers=HEADERS)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        row = response.json()
        self.addCleanup(self.client.delete, f'{URL}/{row["id"]}', headers=HEADERS)
        return row

    def list(self, month):
        response = self.client.get(URL, params={'month': month}, headers={'Sec-Fetch-Site': 'same-origin'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        return response.json()

    def test_one_time_crud(self):
        self.assertEqual(self.list('2024-01'), [])
        row = self.create()
        self.assertIsInstance(row['id'], str)
        self.assertEqual(row, {**ENTRY, 'id': row['id'], 'start_date': ENTRY['date']})
        self.assertEqual(self.list('2024-01'), [row])
        self.assertEqual(self.list('2024-02'), [])
        response = self.client.delete(f'{URL}/{row["id"]}', headers=HEADERS)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b'')
        self.assertEqual(self.list('2024-01'), [])
        self.assertEqual(self.client.delete(f'{URL}/{row["id"]}', headers=HEADERS).status_code, 404)

    def test_loan_and_rent_are_saved_and_returned(self):
        loan = self.create(category='Loan', date='2024-01-01')
        rent = self.create(category='Rent', date='2024-01-02', repeat='monthly')
        self.assertEqual(self.list('2024-01'), [loan, rent])
        self.assertEqual(self.list('2024-02'), [{**rent, 'date': '2024-02-02'}])

    def test_edit_moves_a_one_time_expense_without_creating_a_duplicate(self):
        row = self.create()
        payload = {**ENTRY, 'date': '2024-02-04', 'description': 'Updated', 'amount': '250.25', 'category': 'Rent'}
        response = self.client.put(f'{URL}/{row["id"]}', json=payload, headers=HEADERS)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(response.json(), {**payload, 'id': row['id'], 'start_date': payload['date']})
        self.assertEqual(self.list('2024-01'), [])
        self.assertEqual(self.list('2024-02'), [response.json()])
        self.assertEqual(self.client.put(f'{URL}/{uuid4()}', json=payload, headers=HEADERS).status_code, 404)

    def test_edit_replaces_the_whole_cutoff_series_and_rejects_invalid_end(self):
        row = self.create(date='2024-01-16', category='Loan', repeat='semimonthly')
        payload = {**ENTRY, 'date': row['start_date'], 'category': 'Loan', 'repeat': 'semimonthly', 'amount': '2000.00'}
        path = f'{URL}/{row["id"]}'
        self.assertEqual(self.client.put(path, json={**payload, 'end_date': '2024-01-30'}, headers=HEADERS).status_code, 422)
        self.assertEqual(self.list('2024-01'), [row])
        response = self.client.put(path, json={**payload, 'end_date': '2024-02-15'}, headers=HEADERS)
        self.assertEqual(response.status_code, 200, response.text)
        expected = {**payload, 'end_date': '2024-02-15', 'id': row['id'], 'start_date': row['start_date'], 'date': '2024-01-31'}
        self.assertEqual(response.json(), expected)
        self.assertEqual(self.list('2024-01'), [expected])
        self.assertEqual(self.list('2024-02'), [{**expected, 'date': '2024-02-15'}])

    def test_cutoff_runs_on_the_fifteenth_and_last_day_including_leap_year(self):
        row = self.create(date='2024-01-16', repeat='semimonthly', end_date='2024-03-15')
        self.assertEqual(row['date'], '2024-01-31')
        self.assertEqual(row['start_date'], '2024-01-16')
        self.assertEqual(self.list('2024-01'), [row])
        self.assertEqual(self.list('2024-02'), [{**row, 'date': d} for d in ('2024-02-15', '2024-02-29')])
        self.assertEqual(self.list('2024-03'), [{**row, 'date': '2024-03-15'}])
        self.assertEqual(self.list('2024-04'), [])

    def test_cutoff_rejects_end_before_first_occurrence(self):
        response = self.client.post(URL, json={**ENTRY, 'date': '2024-01-16',
                                    'repeat': 'semimonthly', 'end_date': '2024-01-30'}, headers=HEADERS)
        self.assertEqual(response.status_code, 422)
        self.assertIn('first cutoff', response.json()['detail'])

    def test_monthly_clamps_without_drifting_and_deletes_the_series(self):
        row = self.create(repeat='monthly', end_date='2024-03-31')
        self.assertEqual(self.list('2023-12'), [])
        self.assertEqual(self.list('2024-01'), [row])
        self.assertEqual(self.list('2024-02'), [{**row, 'date': '2024-02-29'}])
        march = self.list('2024-03')
        self.assertEqual(march, [{**row, 'date': '2024-03-31'}])
        self.assertEqual(self.list('2024-04'), [])
        with get_engine().connect() as db:
            count = db.execute(text('SELECT count(*) FROM portfolio.expenses')).scalar_one()
        self.assertEqual(count, 1)
        response = self.client.delete(f'{URL}/{march[0]["id"]}', headers=HEADERS)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.list('2024-01'), [])
        self.assertEqual(self.list('2024-03'), [])

    def test_quarterly_clamps_and_keeps_the_original_interval(self):
        row = self.create(date='2023-11-30', repeat='quarterly')
        self.assertEqual(self.list('2024-01'), [])
        self.assertEqual(self.list('2024-02'), [{**row, 'date': '2024-02-29'}])
        self.assertEqual(self.list('2024-05'), [{**row, 'date': '2024-05-30'}])

    def test_yearly_leap_day_returns_when_calendar_permits(self):
        row = self.create(date='2024-02-29', repeat='yearly')
        self.assertEqual(self.list('2025-02'), [{**row, 'date': '2025-02-28'}])
        self.assertEqual(self.list('2028-02'), [{**row, 'date': '2028-02-29'}])
        self.assertEqual(self.list('2028-03'), [])

    def test_daily_includes_the_end_date_and_sorts_all_occurrences(self):
        one_time = self.create(date='2024-02-04', category='Transport', amount=10)
        daily = self.create(repeat='daily', end_date='2024-02-03')
        self.assertEqual(self.list('2024-02'), [
            {**daily, 'date': '2024-02-01'}, {**daily, 'date': '2024-02-02'},
            {**daily, 'date': '2024-02-03'}, one_time,
        ])
        self.assertEqual(self.list('2024-03'), [])

    def test_weekly_anchors_to_the_original_weekday(self):
        row = self.create(repeat='weekly', end_date='2024-02-28')
        self.assertEqual(self.list('2024-02'), [
            {**row, 'date': day} for day in ('2024-02-07', '2024-02-14', '2024-02-21', '2024-02-28')
        ])

    def test_daily_handles_the_maximum_calendar_date(self):
        row = self.create(date='9999-12-30', repeat='daily')
        self.assertEqual(self.list('9999-12'), [row, {**row, 'date': '9999-12-31'}])

    def test_invalid_expenses_are_rejected_before_writing(self):
        for key, value in (
            ('date', '2023-02-29'), ('date', '2024-01-31T00:00:00Z'),
            ('date', 1706659200), ('description', '  '), ('amount', '0'),
            ('amount', '12.345'), ('amount', '10000000000'), ('amount', 'NaN'),
            ('category', 'Unknown'), ('repeat', 'fortnightly'), ('end_date', '2024-01-30'),
        ):
            with self.subTest(field=key, value=value):
                response = self.client.post(URL, json={**ENTRY, key: value}, headers=HEADERS)
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.list('2024-01'), [])

    def test_requires_a_valid_month(self):
        for params in ({}, {'month': '2024-2'}, {'month': '2024-13'},
                       {'month': '2024-02-01'}, {'month': '0000-01'}):
            with self.subTest(params=params):
                self.assertEqual(self.client.get(URL, params=params, headers=HEADERS).status_code, 422)
