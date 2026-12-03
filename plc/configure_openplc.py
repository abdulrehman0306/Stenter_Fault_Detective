"""Set up OpenPLC at image build time, so it starts ready without clicking.

It does in the settings database what you would otherwise do on the OpenPLC
web page:
  - add the program stenter.st and make it the active program
  - start in RUN mode after power-up
  - add the twin as a Modbus TCP slave device (OpenPLC polls it)
and writes mbconfig.cfg, the file the runtime reads for its slave devices.

Runs inside the image, in /workdir/webserver (see plc/Dockerfile).
"""

import os
import sqlite3
import time

PROGRAM_FILE = "stenter.st"

# The twin's fixed address on the Docker network (docker-compose.yml).
# OpenPLC's Modbus master needs an IP address, not a host name.
TWIN_IP = os.environ.get("TWIN_IP", "172.30.0.10")
TWIN_PORT = 5020
TWIN_DEVICE_ID = 1

# How many of each register type the PLC exchanges with the twin (twin/field_io.py)
DISCRETE_INPUT_COUNT = 4     # -> %IX100.0 .. %IX100.3
COIL_COUNT = 3               # <- %QX100.0 .. %QX100.2
INPUT_REGISTER_COUNT = 12    # -> %IW100 .. %IW111
HOLDING_WRITE_COUNT = 4      # <- %QW100 .. %QW103

POLLING_PERIOD_MS = 100      # how often OpenPLC polls the twin
TIMEOUT_MS = 1000


def configure_database():
    db = sqlite3.connect("openplc.db")

    db.execute("DELETE FROM Programs WHERE File = ?", (PROGRAM_FILE,))
    db.execute("INSERT INTO Programs (Name, Description, File, Date_upload) VALUES (?, ?, ?, ?)",
               ("Stenter section", "Dryer section with states, interlocks and zone PI",
                PROGRAM_FILE, int(time.time())))

    settings = {
        "Start_run_mode": "true",          # run the program right after power-up
        "Modbus_port": "502",              # OpenPLC's own Modbus server for HMI and tests
        "Slave_polling": str(POLLING_PERIOD_MS),
        "Slave_timeout": str(TIMEOUT_MS),
        "Dnp3_port": "disabled",
        "Enip_port": "disabled",
        "snap7": "false",
    }
    for key, value in settings.items():
        db.execute("UPDATE Settings SET Value = ? WHERE Key = ?", (value, key))

    db.execute("DELETE FROM Slave_dev")
    db.execute(
        "INSERT INTO Slave_dev (dev_name, dev_type, slave_id, ip_address, ip_port,"
        " di_start, di_size, coil_start, coil_size, ir_start, ir_size,"
        " hr_read_start, hr_read_size, hr_write_start, hr_write_size, pause)"
        " VALUES (?, 'TCP', ?, ?, ?, 0, ?, 0, ?, 0, ?, 0, 0, 0, ?, 0)",
        ("twin", TWIN_DEVICE_ID, TWIN_IP, TWIN_PORT, DISCRETE_INPUT_COUNT, COIL_COUNT,
         INPUT_REGISTER_COUNT, HOLDING_WRITE_COUNT))
    db.commit()
    db.close()

    with open("active_program", "w") as f:
        f.write(PROGRAM_FILE)


def write_mbconfig():
    """The same file the OpenPLC web page writes when you add a slave device."""
    lines = [
        'Num_Devices = "1"',
        f'Polling_Period = "{POLLING_PERIOD_MS}"',
        f'Timeout = "{TIMEOUT_MS}"',
        "# ------------",
        "#   DEVICE 0",
        "# ------------",
        'device0.name = "twin"',
        f'device0.slave_id = "{TWIN_DEVICE_ID}"',
        'device0.protocol = "TCP"',
        f'device0.address = "{TWIN_IP}"',
        f'device0.IP_Port = "{TWIN_PORT}"',
        'device0.RTU_Baud_Rate = "None"',
        'device0.RTU_Parity = "None"',
        'device0.RTU_Data_Bits = "None"',
        'device0.RTU_Stop_Bits = "None"',
        'device0.RTU_TX_Pause = "0"',
        "",
        'device0.Discrete_Inputs_Start = "0"',
        f'device0.Discrete_Inputs_Size = "{DISCRETE_INPUT_COUNT}"',
        'device0.Coils_Start = "0"',
        f'device0.Coils_Size = "{COIL_COUNT}"',
        'device0.Input_Registers_Start = "0"',
        f'device0.Input_Registers_Size = "{INPUT_REGISTER_COUNT}"',
        'device0.Holding_Registers_Read_Start = "0"',
        'device0.Holding_Registers_Read_Size = "0"',
        'device0.Holding_Registers_Start = "0"',
        f'device0.Holding_Registers_Size = "{HOLDING_WRITE_COUNT}"',
    ]
    with open("mbconfig.cfg", "w") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    configure_database()
    write_mbconfig()
    print("OpenPLC configured: program", PROGRAM_FILE, "and the twin at", TWIN_IP)
