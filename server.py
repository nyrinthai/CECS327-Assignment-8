import json
import os
import socket
from collections import defaultdict
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from getpass import GetPassWarning, getpass
from math import isfinite
from pathlib import Path
from warnings import catch_warnings, simplefilter

from client import ELECTRICITY, MOISTURE, QUESTIONS, REJECTION, WATER


def main():
    try:
        import psycopg
    except ImportError:
        print("Install the database driver with: python -m pip install -r requirements.txt")
        return

    try:
        port = int(input("Enter port number: "))
        if port < 1 or port > 65535:
            raise ValueError("Enter a port number between 1 and 65535.")
        server_ip = input("Enter server IP address: ")
        sensors = load_sensors()
        configure_database_urls(sensors)

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
            server.bind((server_ip, port))
            server.listen(1)
            server.settimeout(0.5)
            print(f"Server listening on port {port}...")
            while True:
                try:
                    connection, address = server.accept()
                except socket.timeout:
                    continue
                print(f"Connection established with {address}")
                try:
                    with connection, connection.makefile("rb") as requests:
                        while True:
                            line = requests.readline(512)
                            if not line.endswith(b"\n"):
                                break
                            data = line[:-1].decode(errors="replace")
                            print(f"Received data: {data}")
                            response = reply(data, sensors, psycopg.connect)
                            connection.sendall((json.dumps(response) + "\n").encode())
                            print(f"Sent response: {response}")
                except OSError:
                    print("Client disconnected.")
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Could not start the server: {error}")
    except KeyboardInterrupt:
        print("Server stopped.")
    except EOFError:
        return


PST = timezone(timedelta(hours=-8), "PST")
MAX_GAP = timedelta(minutes=2)
LITERS_PER_GALLON = 3.785411784
VOLTS = 120
HOUR_WEEK_MONTH = (("1 hour", 1), ("7 days", 7 * 24), ("30 days", 30 * 24))
KINDS = {MOISTURE: "moisture", WATER: "water", ELECTRICITY: "current"}


def load_sensors():
    filename = os.environ.get("DATANIZ_SENSORS_FILE", Path(__file__).with_name("sensors.json"))
    with open(filename, encoding="utf-8") as file:
        sensors = json.load(file)
    for sensor in sensors.values():
        if sensor["house"] not in ("A", "B"):
            raise ValueError("Each sensor must belong to house A or B.")
        for key in ("device", "kind", "field"):
            if not sensor[key]:
                raise ValueError(f"Sensor metadata must include a {key}.")
        shared_since = sensor.get("shared_since")
        if shared_since:
            cutoff = datetime.fromisoformat(shared_since)
            if cutoff.utcoffset() is None:
                raise ValueError("Sharing timestamps must include a UTC offset.")
            sensor["shared_since"] = cutoff
        else:
            sensor["shared_since"] = None
    return sensors


def configure_database_urls(sensors):
    for house in sorted({sensor["house"] for sensor in sensors.values()}):
        setting = f"HOUSE_{house}_DATABASE_URL"
        if not os.environ.get(setting):
            try:
                with catch_warnings():
                    simplefilter("error", GetPassWarning)
                    url = getpass(f"Paste House {house} Neon URI (Enter to skip): ").strip()
            except GetPassWarning:
                raise ValueError(f"This terminal cannot hide input. Set {setting} in Bash first.") from None
            if url:
                os.environ[setting] = url


def reply(question, sensors, connect):
    if question not in QUESTIONS:
        return REJECTION

    from psycopg import Error, ProgrammingError

    try:
        with ExitStack() as stack:
            connections = {}
            rows_by_source = defaultdict(int)

            def fetch(house, asset_uid, field, start, end):
                if house not in connections:
                    setting = f"HOUSE_{house}_DATABASE_URL"
                    url = os.environ.get(setting)
                    if not url:
                        raise ValueError(f"Set {setting} on the server.")
                    try:
                        connections[house] = stack.enter_context(connect(url, connect_timeout=5))
                    except Error as error:
                        code = f", SQLSTATE {error.sqlstate}" if error.sqlstate else ""
                        print(f"House {house} connection error: {type(error).__name__}{code}.")
                        raise ValueError(f"Could not connect to House {house}. Check {setting}.") from None
                readings = read_sensor(connections[house], asset_uid, field, start, end)
                rows_by_source[house] += len(readings)
                return readings

            answer = answer_question(question, sensors, fetch, datetime.now(timezone.utc))
            for house, count in sorted(rows_by_source.items()):
                print(f"Read {count} sensor readings from House {house}'s database.")
            return answer
    except ValueError as error:
        return str(error)
    except Error as error:
        if isinstance(error, ProgrammingError):
            detail = error.diag.message_primary or str(error).partition("\n")[0]
            print(f"Sensor query error: {detail}")
        else:
            print(f"Database request failed ({type(error).__name__}).")
        return "Could not query the sensor database. Check the server configuration."


def read_sensor(connection, asset_uid, field, start, end):
    rows = connection.execute(
        '''SELECT "time", payload::jsonb ->> %s::text
           FROM sensor_data_virtual
           WHERE "time" >= %s AND "time" < %s
             AND payload::jsonb ->> 'asset_uid' = %s
           ORDER BY "time", "createdAt", id''',
        (field, start, end, asset_uid),
    )
    readings = {}
    for timestamp, raw in rows:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if isfinite(value):
            readings[timestamp] = value
    return readings


def sensor_readings(asset_uid, sensor, fetch, start, end):
    house = sensor["house"]
    field = sensor["field"]
    shared_since = sensor.get("shared_since")
    if house == "A" or shared_since is None or shared_since >= end:
        return fetch(house, asset_uid, field, start, end)

    local_start = max(start, shared_since)
    local_readings = fetch("A", asset_uid, field, local_start, end)
    if not local_readings:
        return fetch("B", asset_uid, field, start, end)

    readings = {}
    if start < local_start:
        readings.update(fetch("B", asset_uid, field, start, local_start))

    boundaries = [local_start, *sorted(local_readings), end]
    for left, right in zip(boundaries, boundaries[1:]):
        if right - left > MAX_GAP:
            readings.update(fetch("B", asset_uid, field, left, right))
    readings.update(local_readings)
    return readings


def intervals(samples):
    for (left, first), (right, second) in zip(samples, samples[1:]):
        if right - left <= MAX_GAP and min(first, second) >= 0:
            yield left, right, first, second


def dishwasher_cycles(samples):
    liters = None
    previous_end = None
    for left, right, first, second in intervals(samples):
        if left != previous_end:
            liters = None
        previous_end = right
        if first == 0 and second > 0:
            liters = 0.0
        if liters is not None:
            liters += second
            if second == 0:
                yield liters / LITERS_PER_GALLON
                liters = None


def electricity(meters):
    meter_changes = defaultdict(list)
    for (house, _device, _field), samples in meters.items():
        for left, right, first, second in intervals(sorted(samples.items())):
            watts = (first + second) / 2 * VOLTS
            meter_changes[left].append((house, watts, 1))
            meter_changes[right].append((house, -watts, -1))

    houses = sorted({house for house, _, _ in meters})
    house_watts = dict.fromkeys(houses, 0.0)
    house_kwh = dict.fromkeys(houses, 0.0)
    covered_seconds = 0.0
    active_meters = 0
    previous_time = None
    for timestamp, changes in sorted(meter_changes.items()):
        if active_meters == len(meters):
            seconds = (timestamp - previous_time).total_seconds()
            covered_seconds += seconds
            for house in houses:
                house_kwh[house] += house_watts[house] * seconds / 3_600_000
        for house, change, count in changes:
            house_watts[house] += change
            active_meters += count
        previous_time = timestamp

    if not covered_seconds:
        return "Insufficient overlapping current readings from the configured meters."
    lines = [f"House {house}: {house_kwh[house]:.3f} kWh" for house in houses]
    lines.append(f"Shared meter coverage: {covered_seconds / 3600:.2f} of 24 hours. Estimates assume 120 V and power factor 1.")
    if len(houses) == 2:
        difference = house_kwh["A"] - house_kwh["B"]
        if round(abs(difference), 3) == 0:
            lines.append("The estimates are tied to the displayed precision.")
        else:
            higher = "A" if difference > 0 else "B"
            lines.append(f"House {higher} used {abs(difference):.3f} kWh more during the covered intervals.")
    return "\n".join(lines)


def answer_question(question, sensors, fetch, now):
    hours_needed = 24 if question == ELECTRICITY else HOUR_WEEK_MONTH[-1][1]
    start = now - timedelta(hours=hours_needed)
    sensor_kind = KINDS[question]
    series = defaultdict(dict)
    per_cycle_series = set()
    for sensor_key, sensor in sensors.items():
        if sensor["kind"] == sensor_kind:
            key = sensor["house"], sensor["device"], sensor["field"]
            if sensor.get("reports_liters_per_cycle"):
                per_cycle_series.add(key)
            asset_uid = sensor.get("asset_uid", sensor_key)
            series[key].update(sensor_readings(asset_uid, sensor, fetch, start, now))

    end_label = now.astimezone(PST).strftime("%Y-%m-%d %H:%M:%S %Z")
    lines = [f"Query windows ending {end_label}"]
    if not any(house == "B" for house, _, _ in series):
        lines.append("House A preview. House B sensors have yet to be configured for this query.")
    if question == ELECTRICITY:
        lines.append(electricity(series))
        return "\n".join(lines)

    unit = "US gal/cycle" if question == WATER else "%"
    no_results = "No complete dishwasher cycles found." if question == WATER else "No moisture readings found."
    for label, hours in HOUR_WEEK_MONTH:
        cutoff = now - timedelta(hours=hours)
        values = []
        covered_houses = set()
        for key, readings in series.items():
            samples = sorted((ts, value) for ts, value in readings.items() if ts >= cutoff)
            if question == MOISTURE:
                results = [value for _, value in samples]
            elif key in per_cycle_series:
                results = [value / LITERS_PER_GALLON for _, value in samples if value > 0]
            else:
                results = list(dishwasher_cycles(samples))
            if results:
                covered_houses.add(key[0])
                values.extend(results)
        if values:
            contributors = ", ".join(f"House {house}" for house in sorted(covered_houses))
            lines.append(f"{label}: {sum(values) / len(values):.2f} {unit} ({len(values)} observations, {contributors})")
        else:
            lines.append(f"{label}: {no_results}")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
