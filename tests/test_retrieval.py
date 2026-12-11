import io
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from unittest.mock import patch

import eccodes
import numpy as np

from meteodock import feed, grib


URL = "https://example.test/field.grib2"
RUN = datetime(2026, 12, 1, 21, tzinfo=timezone.utc)


class DownloadTest(unittest.TestCase):
    def test_transient_errors_are_retried_with_backoff(self):
        response = io.BytesIO(b"field")
        response.headers = {"Last-Modified": "test"}
        errors = [HTTPError(URL, 503, "unavailable", {}, None), URLError("timeout")]
        with patch.object(feed.urllib.request, "urlopen", side_effect=[*errors, response]) as open_url, \
                patch.object(feed.random, "uniform", return_value=0), patch.object(feed.time, "sleep") as sleep, \
                self.assertLogs("meteodock.feed", level="WARNING"):
            result = feed.fetch(URL, "test")
        self.assertEqual(open_url.call_count, 3)
        self.assertEqual([call.args for call in sleep.call_args_list], [(5,), (10,)])
        self.assertEqual(result.content, b"field")
        self.assertEqual(result.last_modified, "test")

    def test_404_and_permanent_http_errors_are_not_retried(self):
        for status, error in ((404, feed.NotAvailable), (403, feed.DownloadError)):
            with self.subTest(status=status), \
                    patch.object(feed.urllib.request, "urlopen",
                                 side_effect=HTTPError(URL, status, "test", {}, None)) as open_url, \
                    patch.object(feed.time, "sleep") as sleep:
                with self.assertRaises(error):
                    feed.fetch(URL, "test")
                open_url.assert_called_once()
                sleep.assert_not_called()

    def test_last_attempt_does_not_sleep(self):
        with patch.object(feed.urllib.request, "urlopen", side_effect=TimeoutError("timeout")) as open_url, \
                patch.object(feed.time, "sleep") as sleep, self.assertLogs("meteodock.feed", level="WARNING"):
            with self.assertRaisesRegex(feed.DownloadError, "after 3 attempts"):
                feed.fetch(URL, "test")
        self.assertEqual(open_url.call_count, 3)
        self.assertEqual(sleep.call_count, 2)


@contextmanager
def message(**keys):
    handle = eccodes.codes_grib_new_from_samples("GRIB2")
    try:
        for name, value in {"centre": "edzw", "dataDate": 20261201, "dataTime": 2100, **keys}.items():
            eccodes.codes_set(handle, name, value)
        yield handle
    finally:
        eccodes.codes_release(handle)


class GribTest(unittest.TestCase):
    def test_accumulation_requires_the_requested_run_and_lead(self):
        with message(productDefinitionTemplateNumber=8, shortName="tp", stepRange="0-15m") as handle:
            data = eccodes.codes_get_message(handle)
        values, meta = grib.decode(data)
        grib.validate_field(meta, values.size, "TOT_PREC", RUN, 15)
        for name, run, step, error in (
            ("SNOW_GSP", RUN, 15, "parameter"),
            ("TOT_PREC", RUN + timedelta(hours=3), 15, "run"),
            ("TOT_PREC", RUN, 60, "lead"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(grib.FieldMismatch, error):
                grib.validate_field(meta, values.size, name, run, step)
        with self.assertRaisesRegex(grib.FieldMismatch, "grid mismatch"):
            grib.validate_field(meta, values.size, "TOT_PREC", RUN, 15, grid_uuid="other", grid_size=1)

    def test_soil_depth_is_checked_in_metres(self):
        with message(discipline=2, parameterCategory=3, parameterNumber=18, typeOfFirstFixedSurface=106,
                     scaleFactorOfFirstFixedSurface=3, scaledValueOfFirstFixedSurface=5, step=1) as handle:
            data = eccodes.codes_get_message(handle)
        values, meta = grib.decode(data)
        grib.validate_field(meta, values.size, "T_SO", RUN, 60, ("106", "0.005"))
        with self.assertRaisesRegex(grib.FieldMismatch, "fixed surface"):
            grib.validate_field(meta, values.size, "T_SO", RUN, 60, ("106", "0.01"))

    def test_incomplete_or_multiple_messages_are_rejected(self):
        with message() as handle:
            data = eccodes.codes_get_message(handle)
        for invalid in (b"<html>not GRIB</html>", data[:-4], data + data):
            with self.assertRaises(grib.DecodeError):
                grib.decode(invalid)

    def test_only_bitmap_missing_values_become_nan(self):
        with message(bitmapPresent=1, missingValue=8888) as handle:
            values = np.full(eccodes.codes_get_size(handle, "values"), 9999.0)
            values[0] = 8888
            eccodes.codes_set_values(handle, values)
            data = eccodes.codes_get_message(handle)
        decoded, _ = grib.decode(data)
        self.assertTrue(np.isnan(decoded[0]))
        self.assertEqual(decoded[1], 9999.0)
