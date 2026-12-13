# /// script
# dependencies = ["earthkit-meteo==1.4.0", "numpy"]
# ///
"""Every thermo function needs scipy, which is not an install requirement of earthkit-meteo."""

import importlib.util

import numpy as np
from earthkit.meteo import thermo

assert importlib.util.find_spec("scipy") is None, "scipy is installed: not a valid reproducer"

t = np.array([293.15])  # 20 degC
td = np.array([283.15])  # 10 degC
try:
    rh = thermo.relative_humidity_from_dewpoint(t, td)
    print("NOT REPRODUCED: relative humidity", rh, "%")
except ModuleNotFoundError as e:
    print("REPRODUCED:" if e.name == "scipy" else "NOT REPRODUCED:", e)
