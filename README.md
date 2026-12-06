# CECS 327 Assignment 8

This project uses a Python TCP client and server to query DataNiz sensor readings stored in NeonDB. The client displays the three questions from the assignment.

## Run the demo

1. From the repo folder, install the driver with `python -m pip install -r requirements.txt`.
2. Run `python server.py`. Enter port `5000`, IP address `127.0.0.1`, and the read-only Neon URI when prompted. Use the database that contains `sensor_data_virtual`.
3. In a second terminal, run `python client.py`. Enter IP address `127.0.0.1` and port `5000`.
4. Copy one of the questions shown in the client. Enter `hello` to test invalid input. Press Enter on a blank line to exit the client, then press Ctrl+C in the server terminal.

A live two-house run needs both Neon URIs and both houses' entries in `sensors.json`. Use the payload's `asset_uid` as the key and fill in `house`, `device`, `kind`, and `field`. If a board sends multiple fields, give each additional entry a unique key and set its `asset_uid` to the board ID from the payload. For boards shared into House A, also set `shared_since` to the actual sharing time with its UTC offset. Restart the server after editing the file. Keep the URIs out of GitHub.

## How the server works

`sensors.json` tells the server which house owns each sensor and which payload field to read. House A readings come from its own database. For a shared House B sensor, the server uses House B's original database for readings before sharing and for gaps in the local copy. A dictionary keyed by timestamp per sensor keeps duplicate readings from counting twice. The server terminal shows which databases supplied readings.

- **Moisture** averages percentages over the past hour, 7 days, and 30 days.
- **Dishwasher water** averages complete cycle totals in US gallons. For House A, the server sums water readings between a zero-to-positive transition and the next zero. House B reports liters per cycle, so `reports_liters_per_cycle` tells the server to use each positive reading as a cycle total.
- **Electricity** estimates kWh at 120 V and power factor 1 over intervals covered by all configured meters. The result shows the covered portion of the past 24 hours.

The client displays timestamps in PST (UTC−8).
