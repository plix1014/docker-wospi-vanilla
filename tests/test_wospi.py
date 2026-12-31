import datetime
import struct
from pathlib import Path

import pytest

import wospi


@pytest.mark.parametrize(
    ('raw', 'expected'),
    [
        (b'\xf4\x01', 500),
        (b'\x00\x00', 0),
        (b'\xff\xff', -1),
        (b'\xce\xff', -50),
        (b'\xff\x7f', None),  # missing minimum or current value
        (b'\x00\x80', None),  # missing maximum
    ],
)
def test_unpack_temp_returns_signed_value(raw: bytes, expected: float | None) -> None:
    assert wospi.unpackTemp(raw, 0) == expected


def test_unpack_temp_respects_offset() -> None:
    packet = struct.pack('<Bhh', 7, 123, -45)
    assert wospi.unpackTemp(packet, 3) == -45
    assert wospi.unpackTemp(packet, 3, 10.0) == -4.5


@pytest.mark.parametrize(
    ('temperature', 'expected'),
    [
        (72.4, 't072r'),
        (101.0, 't101r'),
        (-0.4, 't000r'),
        (-5.0, 't-05r'),
        (-12.0, 't-12r'),
    ],
)
def test_uiview_file_has_three_character_aprs_temperature(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, temperature: float, expected: str
) -> None:
    monkeypatch.setattr(wospi, 'LPS', True, raising=False)
    monkeypatch.setattr(wospi, 'wxDict', {
        'TIMESTAMP_APRS': 'Jan 01 2026 12:00',
        'WINDDIR': '180',
        'WIND_MPH': 5,
        'GUST10_MPH': 9,
        'OUTTEMP_F': temperature,
        'RAINFALL60_MM': 0.0,
        'RAINFALL24H_MM': 0.0,
        'DAYRAIN_MM': 0.0,
        'OUTHUM_P': 80,
        'BAROMETER_HPA': 1013.2,
    })
    output = tmp_path / 'uiview.txt'

    wospi.writeUIViewFile(str(output))

    assert f'g009{expected}000' in output.read_text()


@pytest.fixture
def station(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Complete test data without a serial console, restored after each test."""
    monkeypatch.setattr(wospi, 'wxDict', {})
    monkeypatch.setattr(wospi, 'wxMinMax', {})
    monkeypatch.setattr(wospi, 'LPS', True)
    monkeypatch.setattr(wospi, 'TMPPATH', f'{tmp_path}/')
    monkeypatch.setattr(wospi, 'upSince', datetime.datetime.now(), raising=False)
    monkeypatch.setattr(wospi, 'cnt', 1, raising=False)
    wospi.insertTestData()
    wospi.wxDict['DATAERROR'] = False
    wospi.wxDict['GUST10DIR'] = '042'  # readLoop2 stores a string, insertTestData an int


def read_loop2(monkeypatch: pytest.MonkeyPatch, dew_point: int, wind_chill: int) -> None:
    packet = bytearray(100)
    struct.pack_into('<h', packet, 2 + 28, dew_point)
    struct.pack_into('<h', packet, 2 + 35, wind_chill)
    monkeypatch.setattr(
        wospi, 'request_packet', lambda *args, **kwargs: (bytes(packet), bytes(packet))
    )
    assert wospi.readLoop2() == 0


def test_loop2_accepts_negative_dew_point(
    station: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    read_loop2(monkeypatch, dew_point=-10, wind_chill=-20)

    assert wospi.wxDict['DEWPOINT_F'] == -10
    assert wospi.wxDict['WC_F'] == -20
    assert wospi.wxDict['DATAERROR'] is False


def test_loop2_without_sensor_flags_data_error(
    station: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    wospi.wxDict['OUTTEMP_F'] = wospi.wxDict['OUTTEMP_C'] = None

    read_loop2(monkeypatch, dew_point=255, wind_chill=255)

    assert wospi.wxDict['DEWPOINT_F'] is None
    assert wospi.wxDict['WC_F'] is None
    assert wospi.wxDict['DATAERROR'] is True


def test_weather_report_marks_missing_temperatures(station: None, tmp_path: Path) -> None:
    for key in ('OUTTEMP_F', 'OUTTEMP_C', 'DEWPOINT_F', 'DEWPOINT_C'):
        wospi.wxDict[key] = None
    wospi.wxMinMax.clear()  # HILOWS has not been read yet when the outage starts at boot
    output = tmp_path / 'wxdata.txt'

    wospi.writeWxDataAsText(str(output))

    report = output.read_text()
    assert 'Outside Air Temperature ..... : Not available' in report
    assert 'Dew Point Temperature ....... : Not available' in report


def test_min_max_report_marks_missing_extremes(
    station: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeConsole:
        in_waiting = 0

        def reset_input_buffer(self) -> None:
            pass

    packet = bytearray(439)
    struct.pack_into('<h', packet, 48, 32767)  # day minimum
    struct.pack_into('<h', packet, 50, -32768)  # day maximum
    struct.pack_into('<h', packet, 58, -50)  # month minimum
    monkeypatch.setattr(wospi, 'wx', FakeConsole())
    monkeypatch.setattr(wospi, 'wxWrite', lambda command: None)
    monkeypatch.setattr(wospi.time, 'sleep', lambda seconds: None)
    monkeypatch.setattr(
        wospi, 'request_packet', lambda *args, **kwargs: (bytes(packet), bytes(packet))
    )
    wospi.wxDict['INTEMP_F'] = wospi.wxDict['INTEMP_C'] = None
    output = tmp_path / 'minmax.txt'

    wospi.hiLows()
    wospi.writeWxMinMaxAsText(str(output))

    report = output.read_text()
    today = next(line for line in report.splitlines() if line.startswith(' Today'))
    assert today.count('n/a') == 2
    assert 'MIN -20.6&deg;C / -5.0&deg;F' in report
    assert 'Console Temperature . : n/a' in report
    assert wospi.wxDict['FREEZE'] is False
