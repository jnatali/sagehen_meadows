#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DAILY ET CALCULATION SCRIPT
Created on  Sat 7 Feb 11:37 AM
@author: jnatali, klsmittle

Calculates daily ET (from groundwater, in mm) according to different methods, 
starting with simplest:
    - White 1932 with constant Sy* (soil texture at center of 
                                    Loheide et al 2005 Fig 10); 
    - White 1932 with weighted average Sy* (weighted according to Sy of each
                                           soil layer x layer thickness);
    - White 1932 with Duke 1972 approach to Sy* (based on soil text at WTD +
                                                 estimated capillary fringe
                                                 via Brooks and Corey 1964);
    - White 1932 with VG approach to Sy* (TODO: need to document)
    - Shah et al 2007? approach based on % of PET (via an extinction function
                centered on rooting depth, not considering daily GW flux).

TODO: JN to Review and document VG ET calc function, results seem
                                                     plausible for now
                                                     
Plots a comparison of ET calcluations (each method) + PET + 
        subdaily GW log data and soil profile

Saves ET calcs in a csv (note that masked days have no data for ET calcs)

"""
# ---- IMPORTS ---

# import all required libraries
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import sys
from pathlib import Path
import numpy as np
import seaborn as sns

# TODO: no longer used libraries, any reason to keep?
#import os
#import datetime
#from matplotlib.gridspec import GridSpec

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(PROJECT_ROOT))

import scripts.groundwater.well_utils as well_utils

# ---- INITIALIZE GLOBAL VARIABLES ---

## Specific Yield values
SY_STAR = 0.04 # center of sand, silt and clay in Loheide et al 2005 Fig 10
# Coarse or organic layers have no Brooks-Corey or VG parameters in
# lookup tables, so they get a fixed Sy. 
# TODO: Address REDUNDANCY, also recorded in sy_lookup.csv with citations
SY_GRAVEL = 0.13 # Sy  = 0.13 med gravel in Johnson (1967) Table 28
SY_HOF = 0.4 # Sy, peaty soils, high organic matter, fibrous, undecomposed
# SY_HOF source: Boelter 1969, Grover and Baldock 2013, Menberu et al 2021
SY_HO = 0.12 # Sy, peaty soils, high organic matter, decomposed
# SY_HO source: Boelter 1969, Boelter 1974, Kechavarzi et al 2007
FIXED_SY_CODES = {'GR': SY_GRAVEL, 'HO': SY_HO, 'HOF': SY_HOF}
# Layers that break the capillary connection when they sit entirely above
# the water table: pores too large to hold a capillary fringe.
CAPILLARY_BREAK_CODES = ['GR', 'HOF']

## ET Calc Settings
SMOOTH = False # Smooth recharge?
SMOOTH_DAYS = 2 # only if SMOOTH = True
WELL_DEPTH_BUFFER_mm = 10 # for sensing bottom of well, filter out bad data
NEG_ET_FILTER = False # for removing negative ET results prior to plot

## PET (or reference ET) Calc Settings
PET_COL = "PET_PM_mm_day" # Use Penman-Monteith for ref ET
#PET_COL = "PET_PT_mm_day" # Use Priestley-Taylor for ref ET, similar to PM

# If True, Duke and VG set ET equal to PET when gw_00 <= 0.; otherwise ET
# TODO: Code only works if False.
#       If important, need to review and refactor code to handle PET assignmt.
USE_PET_IF_STAND_WATER = False

# Parameters required from each lookup table
DUKE_PARAM_NAMES = ['phi', 'Sr', 'ha_cm', 'lambda']
VG_RETENTION_NAMES = ['theta_r', 'theta_s', 'alpha', 'n']
VG_PARAM_NAMES = VG_RETENTION_NAMES + ['Ks']

# TODO: For root depths, use direct field observation of root depth in soil profile date
# Define typical root depths for plant functional types (in cm).
# Adjust these values based on your site's specific ecology.
PLANT_ROOT_DEPTHS = {
    'Willow': 0.0,             # Deep-rooted: bypasses shallow gravel
    'Sedge': 0.0,               # Medium-rooted
    'Mixed Herbaceous': 0.0     # Shallow-rooted
}

# Columns returned by every White-method ET function
WHITE_OUTPUT_COLUMNS = ["date", "doy", "year", "well_id", "ET_gw_mm",
                        "R_mm", "S_mm", "Sy_star", "method_id", "gw_00"]
    
## Directory and Filenames based on structure in github
groundwater_data_dir = PROJECT_ROOT / 'data/field_observations/groundwater/'
groundwater_subdaily_filepath = groundwater_data_dir / 'loggers/PROCESSED/groundwater_subdaily.csv'
groundwater_max_filepath = groundwater_data_dir / 'well_depth_max_mud.csv'

soil_data_dir = PROJECT_ROOT / 'data/field_observations/soil/'
soil_data_filepath = soil_data_dir / 'soil_survey_PROCESSED.csv'

weather_data_dir = PROJECT_ROOT / 'data/station_instrumentation/climate/'
weather_subdaily_filepath = weather_data_dir / 'Weather_2010_2025_10min_SagehenTower1.csv'

et_data_dir = PROJECT_ROOT / 'data/et/'
sy_data_filepath = et_data_dir / 'sy_lookup.csv' 
sy_save_filepath = et_data_dir / 'sy_by_well.csv'

# TODO: Source of Shah_extinction_depth.csv is ??
extinction_data_filepath = et_data_dir / 'Shah_extinction_depth.csv'

# Source of duke_lookup.csv is Rawls et al 1982
duke_lookup_filepath = et_data_dir / 'duke_lookup.csv'

# Source of van_genucthen_lookup.csv is Schaap (2002) 
#       table of Rosetta Class average hydraulic parameters at
#       https://cales.arizona.edu/research/rosetta/rosetta.html#lookup_table
# And described in Schaap et al 2001.
vangen_lookup_filepath = et_data_dir / 'ROSETTA_Van_Genuchten_Lookup.csv'

pet_well_data_filepath = et_data_dir / 'pet_wells_2025.csv'
pet_station_data_filepath = et_data_dir / 'pet_station.csv'

lai_data_dir = PROJECT_ROOT / 'data/field_observations/vegetation/LAI/'
lai_data_filepath = lai_data_dir / 'LAI_2025_Corrected.csv'

save_plots_dir = PROJECT_ROOT / 'results/plots/ET/'

# ---- FUNCTIONS ---

## TODO: Split out a weather_util.py for the entire project (longer-term goal)

# TODO: rm from plot to improve performance, otherwise loading weather data 2x
#       but keep code for future use.
def load_precip_for_years(
    precip_csv_path: str,
    years: int | list[int],
    ) -> pd.DataFrame:
    """
    Load only precipitation data for specific year(s) from a large CSV.

    Parameters
    ----------
    precip_csv_path : str
        Path to CSV file
    years : int or list[int]
        Year or list of years to load

    Returns
    -------
    pd.DataFrame
        Columns: time (datetime), precip_mm (float)
    """

    if isinstance(years, int):
        years = [years]

    # --- Read only the datetime and precipitation columns ---
    df = pd.read_csv(
        precip_csv_path,
        usecols=["time", "precipitation-geonor-mm"],
        parse_dates=["time"],
        date_format="%m/%d/%y %H:%M"
    ).rename(columns={"precipitation-geonor-mm": "precip_mm"})

    # --- Filter to the desired years ---
    df["year"] = df["time"].dt.year
    df = df[df["year"].isin(years)].copy()
    df = df.drop(columns="year")  # optional

    # --- include date in returned df
    #df["date"] = df["time"].dt.date
    return df


def daily_cumulative_precip(precip_df) -> pd.DataFrame:
    """
    Calculate daily cumulative precipitation (mm).

    Parameters
    ----------
    precip_df : DataFrame
        Columns: time, precip_mm

    Returns
    -------
    DataFrame
        Columns: date, precip_mm_day
    """

    # ensure datetime dtype
    if not pd.api.types.is_datetime64_any_dtype(precip_df["time"]):
        precip_df["time"] = pd.to_datetime(precip_df["time"])

    precip_df["date"] = precip_df["time"].dt.floor("D")

    daily = (
        precip_df
        .groupby("date", as_index=False)["precip_mm"]
        .sum()
        .rename(columns={"precip_mm": "precip_mm_day"})
    )

    return daily


def update_wells(df: pd.DataFrame) -> pd.DataFrame:
    """
    Validates files with well_ids
    Returns a valided dataframe with corrected well_ids.

    Parameters
    ----------
    df : pd.DataFrame
        DataFrame with well_ids 
    """
    # Rename well_ids and validate

    # Correct the well_ids using the STATIC function 
    #df = well_utils.correct_well_ids_static(df)
    
    # TODO: Correct well_ids with the original function (capture E5S to KHT-1)
    df = well_utils.correct_well_ids(df, datetime_name="date")
    
    # Validate the well_ids to ensure no bad data slipped through
    df = well_utils.validate_well_ids(df, id_col="well_id")
    return  df 

def load_all_groundwater(gw_dir) -> pd.DataFrame:
    """
    Load all subdaily groundwater data

    """
    dfs = []
    
    # TODO: filter files to checkout from gw_dir
    for f in gw_dir:
        df = pd.read_csv(f, parse_dates=["DateTime"])
        dfs.append(df)
    
    gw = (
        pd.concat(dfs, ignore_index=True)
        .rename(columns={"DateTime": "datetime"})
        .sort_values(["well_id", "datetime"])
    )

    return gw
    
def get_daily_gw_levels(gw_df) -> pd.DataFrame:
    """
    Get groundwater levels at key times for calculating ET via White method
    from subdaily groundwater data
    
    
    Returns:
    a validated dataframe with daily groundwater variables 
        (needed to calculate ET)for each well_id
    """
    df = gw_df.copy()

    assert "ground_to_water_m" in gw_df.columns, 'field_observations'
    df["ground_to_water_mm"] = df["ground_to_water_m"] * 1000
    
    df["date"] = df["datetime"].dt.floor("D")
    df["time"] = df["datetime"].dt.strftime("%H:%M")
    
    # get daily extrema
    daily_extrema = (
        df.groupby(["well_id", "date"], as_index=False)
        .agg(
            gw_min=("ground_to_water_mm", "min"), #shallowest
            gw_max=("ground_to_water_mm", "max"), #deepest
        )
    )

    # get groundwater levels for the following times
    times=("00:00", "04:00")
    
    daily = (
        df[df["time"].isin(times)]
        .pivot_table(
            index = ["well_id", "date"],
            columns="time",
            values="ground_to_water_mm",
            )
        .rename(columns={"00:00":"gw_00", "04:00": "gw_04"})
        .reset_index()
        )
    
    # Attach extrema from the complete subdaily dataset.
    daily = daily.merge(
        daily_extrema,
        on=["well_id", "date"],
        how="left",
        validate="one_to_one",
    )
    
    # Associate each midnight reading with the preceding calendar day.
    next_midnight = (
        daily[["well_id", "date", "gw_00"]]
        .rename(columns={"gw_00": "gw_24"})
        .copy()
    )
    next_midnight["date"] = next_midnight["date"] - pd.DateOffset(days=1)

    daily = daily.merge(
        next_midnight,
        on=["well_id", "date"],
        how="left",
        validate="one_to_one",
    )
    
    # enforce data completeness; drop  dates without needed gw levels
    daily = daily.dropna(subset=["gw_04", "gw_24"])
    # alternative enforcement
    #assert not daily[["gw_04", "gw_24"]].isna().any().any()
    
    daily["doy"] = daily["date"].dt.dayofyear
    daily["year"] = daily["date"].dt.year

    #ensure that wells are updated with their most recent names
    daily = update_wells(daily)
    return daily

# TODO: To improve performance, only open the weather csv 1x for  precip, temp
def get_daily_temperature(weather_subdaily_filepath: str) -> pd.DataFrame:
    """
    Loads massive sub-daily weather data, extracts the 25ft air temp, 
    calculates the daily average, and converts it to Fahrenheit.
    """
    # 1. Load only the necessary columns to save memory
    cols_to_load = ['time', 'air-temp-25-ft-avg-degc']
    weather_df = pd.read_csv(weather_subdaily_filepath, usecols=cols_to_load)
    
    # 2. Convert to datetime
    weather_df['time'] = pd.to_datetime(weather_df['time'])
    
    # 3. Resample to daily average
    daily_weather = weather_df.resample('D', on='time').mean().reset_index()
    
    # 4. Create merge-friendly columns 
    daily_weather['year'] = daily_weather['time'].dt.year
    # (Deleted clean_date since we no longer use it)
    
    # 5. Rename the columns for clarity, turning 'time' into 'date'
    daily_weather = daily_weather.rename(columns={
        'air-temp-25-ft-avg-degc': 'temp_25ft_C',
        'time': 'date'
    })
    
    # Return the dataframe 
    return daily_weather[['year', 'date', 'temp_25ft_C']]

def add_PET_to_gw(daily_gw: pd.DataFrame,
            well_pet: pd.DataFrame, 
            station_pet: pd.DataFrame, 
            #year: int, 
            pet_col: str) -> pd.DataFrame:
    """
    Adds daily PET data to groundwater records.

 Well PET is matched by date and well_id. Station PET is matched by date.
    PET_used_mm_day uses well PET when present, otherwise station PET.

    Parameters
    ----------
    daily_gw : DataFrame
        Daily groundwater records with 'date' and 'well_id'.
    well_pet : DataFrame
        Well PET records with 'Date', 'well_id', and pet_col.
    station_pet : DataFrame
        Station PET records with 'Date' and pet_col.
    pet_col : str
        Source column, e.g. 'PET_PM_mm_day' or 'PET_PT_mm_day'.

    Returns
    -------
    DataFrame
        A copy of daily_gw with PET values, source, and method added.
        Missing PET remains NaN; it is never replaced with zero.
    """
    
    required = [
        (daily_gw, {"date", "well_id"}, "daily groundwater"),
        (well_pet, {"Date", "well_id", pet_col}, "well PET"),
        (station_pet, {"Date", pet_col}, "station PET"),
        ]
    
    for frame, columns, name in required:
        missing = columns - set(frame.columns)
        if missing:
            raise ValueError(f"{name} is missing columns: {sorted(missing)}")

    pet_output_cols = {
        "PET_well_mm_day",
        "PET_station_mm_day",
        "PET_method",
    }    
    
    existing = pet_output_cols & set(daily_gw.columns)
    if existing:
        raise ValueError(
            f"Groundwater data already contains PET columns: {sorted(existing)}"
        )

    gw = daily_gw.copy()
    well = well_pet[["Date", "well_id", pet_col]].copy()
    station = station_pet[["Date", pet_col]].copy()
    
    well = well.rename(columns={
        "Date": "date",
        pet_col: "PET_well_mm_day",
        })
    station = station.rename(columns={
        "Date": "date",
        pet_col: "PET_station_mm_day",
        })
    
    # Assumes these dates represent the same local calendar-day convention.
    for frame, name in [
        (gw, "groundwater"),
        (well, "well PET"),
        (station, "station PET"),
    ]:
        frame["date"] = pd.to_datetime(frame["date"], errors="raise")
        if frame["date"].isna().any():
            raise ValueError(f"{name} contains missing dates.")
        frame["date"] = frame["date"].dt.normalize()

    gw = gw.merge(
        well,
        on=["date", "well_id"],
        how="left",
        validate="one_to_one",
    )
    gw = gw.merge(
        station,
        on="date",
        how="left",
        validate="many_to_one",
    )

    gw["PET_method"] = pet_col
    
    return gw

# def get_PET(data_df: pd.DataFrame,
#             pet_df: pd.DataFrame, 
#             station_PET_df: pd.DataFrame, 
#             year: int, 
#             pet_col: str = "PET_PM_mm_day") -> pd.DataFrame:
#     """
#     Merges well-specific PET and station PET dataframes for a given year.

#     Parameters
#     ----------
#     data_df : pd.DataFrame
#         DataFrame containing the main dataset.
#     pet_df : pd.DataFrame
#         DataFrame containing well-specific PET data.
#     station_PET_df : pd.DataFrame
#         DataFrame containing station PET data.
#     year : int
#         Year to filter the data on.
#     pet_col : str, optional
#         Column name for PET values in the input dataframes. Default is "PET_mm_day".

#     Returns
#     -------
#     pd.DataFrame
#         Merged DataFrame with well-specific and station PET values for the specified year.
#     """
#     # Clean and standardize PET dataframe dates
#     pet_clean = pet_df.copy()
#     pet_clean["Date"] = pd.to_datetime(pet_clean["Date"])
#     pet_clean = pet_clean.rename(columns={pet_col: "PET_mm_day"})

#     # If a station PET dataframe is provided, clean and standardize it too
#     if station_PET_df is not None:
#         station_PET_clean = station_PET_df.copy()

#         station_PET_clean["Date"] = pd.to_datetime(
#             station_PET_clean["Date"]
#         )

#         # Filter the station PET data strictly for the requested year
#         station_PET_clean_year = station_PET_clean[
#             station_PET_clean["Date"].dt.year == year
#         ].copy()

#         # Rename the station PET column to differentiate it from the well-specific PET column during merge
#         station_PET_clean_year = station_PET_clean_year.rename(
#             columns={pet_col: "station_PET_mm_day"}
#         )

#     # MERGE DATASETS
#     # Left merge the primary PET data into the daily groundwater dataframe
#     # Match on both 'date' and 'well_id' so each well gets its specific daily PET
#     merged_df = data_df.merge(
#         pet_clean[["Date", "well_id", "PET_mm_day"]],
#         left_on=["date", "well_id"],
#         right_on=["Date", "well_id"],
#         how="left",
#     )

#     # Left merge the station PET data (matches only by date, as station applies globally)
#     if station_PET_df is not None:
#         merged_df = merged_df.merge(
#             station_PET_clean_year[["Date", "station_PET_mm_day"]],
#             left_on=["date"],
#             right_on=["Date"],
#             how="left",
#         )
#     return merged_df

def calculate_storage_recharge(df: pd.DataFrame) -> pd.DataFrame:
    """
    Calculate storage and recharge terms for ET calculations.

    Parameters:
    df: daily groundwater dataframe with gw levels at key times

    Returns:
    DataFrame with additional columns for storage and recharge
    """
    df = df.copy()
    
    # Calculate R, overnight recharge rate in mm/day
    df["R_mm"] = 24.0 * (df["gw_00"] - df["gw_04"]) / 4.0
    
    # Calculate s, daily storage change (mm)
    df["S_mm"] = df["gw_24"] - df["gw_00"] 
    
    # JN 12/17/2026: If min_periods>1, NAN values for R or S and VG calcs fail
    def _smooth(s):
        return s.rolling(window=SMOOTH_DAYS, min_periods=1).mean()
    
    # if SMOOTH, smooth the resulting daily components 
    if SMOOTH:
        df['R_mm'] = df.groupby('well_id')['R_mm'].transform(_smooth)
        df['S_mm'] = df.groupby('well_id')['S_mm'].transform(_smooth)

    return df

def process_date_and_year(df, raw_date_col, year):
        df_clean = df.copy()
        df_clean['date_dt'] = pd.to_datetime(df_clean[raw_date_col])
        return df_clean[df_clean['date_dt'].dt.year == year]

def prepare_merged_et_df(
    df_input: pd.DataFrame,
    #pet_df: pd.DataFrame,
    #station_PET_df: pd.DataFrame = None,
    df_well_logs: pd.DataFrame = None,
    #pet_col: str = "PET_mm_day",
    year: int = 2025,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Helper function to perform shared data cleaning, filtering,
    cover mapping, and well log depth conversions.
    """
    # TODO ensure that all of the datetimes work
    #      and that the merge is correct.
    
    # Retrieve 'plant_type' and other well categories
    df = well_utils.get_well_categories(df_input)

    # Ensure the 'year' column is numeric
    df["year"] = pd.to_numeric(df["year"], errors="coerce")
    df_year = df[df["year"] == year].copy()

    # Convert dates to pandas datetime objects for accurate merging later
    df_year["date"] = pd.to_datetime(df_year["date"])

    # DEFINE LAND COVER & PREPARE SOIL LOGS
    def map_to_cover(plant):
        if plant in ["Sedge", "Mixed Herbaceous"]:
            return "Grass"
        elif plant in ["Willow", "Lodgepole Pine"]:
            return "Forest"
        # If the plant isn't explicitly defined above, crash, name the culprit
        raise ValueError(f"DATA ERROR: Unrecognized plant type '{plant}' found in dataset. Cannot map to cover_type.")

    df_year["cover_type"] = df_year["plant_type"].apply(map_to_cover)

    # Prepare well logs: Ensure depths are in millimeters 
    #       to match the water table depth (gw_00)
    logs = df_well_logs.copy()
    if "start_depth_mm" not in logs.columns:
        logs["start_depth_mm"] = logs["start_depth_cm"] * 10.0
        logs["stop_depth_mm"] = logs["stop_depth_cm"] * 10.0

    return df_year, logs


def calculate_short_deployment_white_vars(daily_df: pd.DataFrame) -> pd.DataFrame:
    """
    Applies the 3-day White method workaround for short 2021 logger deployments.
    Uses 'R_mm' and 'S_mm' columns to match downstream Duke Sy requirements.
    Fails loudly if critical data or dates are missing.
    """
    # ==========================================
    # 1. STRICT DATA TRIPWIRES
    # ==========================================
    if daily_df.empty:
        raise ValueError("DATA ERROR: The provided dataframe is completely empty.")
        
    if daily_df['date'].isna().any():
        raise ValueError("DATA ERROR: Found missing (NaT/NaN) dates in the dataset. Clean your dates before running.")
        
    # Updated to look for the specific R_mm and S_mm columns
    required_cols = ['R_mm', 'S_mm']
    for col in required_cols:
        if col not in daily_df.columns:
            raise ValueError(f"DATA ERROR: Missing required column '{col}' in the dataset.")

    # ==========================================
    # 2. ISOLATE DEPLOYMENT CHUNKS
    # ==========================================
    df = daily_df.copy()
    df['date'] = pd.to_datetime(df['date'])
    df = df.sort_values(by=['well_id', 'date'])
    
    # Calculate days between rows to find gaps
    df['gap_days'] = df.groupby('well_id')['date'].diff().dt.days
    df['is_new_deployment'] = (df['gap_days'] > 1) | df['gap_days'].isna()
    df['deployment_id'] = df.groupby('well_id')['is_new_deployment'].cumsum()
    
    processed_frames = []
    
   
    # 3. APPLY 3-DAY WORKAROUND
   
    for (well, dep_id), dep_data in df.groupby(['well_id', 'deployment_id']):
        
        if len(dep_data) == 3:
            # Tripwire specifically for the 3-day calculation using R_mm and S_mm
            if dep_data[['R_mm', 'S_mm']].isna().any().any():
                 raise ValueError(f"DATA ERROR: Well {well} has a 3-day deployment but is missing R_mm or S_mm data.")
                 
            # --- RECHARGE (R) CALCULATION ---
            # Extract the nightly recharge for the first two nights using the correct column
            r_night_1 = dep_data.iloc[0]['R_mm']
            r_night_2 = dep_data.iloc[1]['R_mm']
            r_avg = (r_night_1 + r_night_2) / 2.0
            
            # --- STORAGE (S) CALCULATION ---
            # Extract the full 24-hour storage change from the middle day
            s_single_day = dep_data.iloc[1]['S_mm']
            
            # Overwrite the middle day's values with the processed 3-day workaround values
            dep_data.loc[dep_data.index[1], 'R_mm'] = r_avg
            dep_data.loc[dep_data.index[1], 'S_mm'] = s_single_day
            
            # PHYSICALLY DELETE DAY 1 AND DAY 3
            # By slicing the dataframe to only include the middle row (index 1), 
            # the partial days are dropped before being added to processed_frames
            dep_data = dep_data.iloc[[1]]
            
        processed_frames.append(dep_data)
        
    final_df = pd.concat(processed_frames, ignore_index=True)
    
    return final_df.drop(columns=['gap_days', 'is_new_deployment', 'deployment_id'])


def calculate_vg_theta(h, theta_r, theta_s, alpha, n):
    """
    Calculates the volumetric water content (theta) at a suction (matric)
    head h (cm, positive above the water table) using the van Genuchten (1980)
    soil water retention function, with the Mualem constraint m = 1 - 1/n.

    Works on single numbers, numpy arrays or pandas Series.
    """
    # At or below the water table (h <= 0), the soil is fully saturated.
    # Clipping h to 0 makes the formula return exactly theta_s there,
    # row by row, without needing an if-statement.
    h = np.maximum(h, 0.0)

    # The m parameter is derived directly from n (Mualem assumption).
    m = 1.0 - (1.0 / n)
    return theta_r + (theta_s - theta_r) / ((1.0 + (alpha * h) ** n) ** m)


def OLD_calculate_vg_theta(h, theta_r, theta_s, alpha, n):
    """
    Calculates the volumetric water content (theta) 
    at a specific suction (or matric) head (h in cm, positive above the 
    water table) using the van Genuchten (1980) soil water retention function,
    with the Mualem constraint m = 1 - 1/n.

    Works on single numbers, numpy arrays or pandas Series.
    """
    # If the soil is at or below the water table, it is fully saturated.
    if h <= 0:
        return theta_s
        
    # The m parameter is derived directly from n using the standard Mualem assumption.
    m = 1.0 - (1.0 / n)
    return theta_r + (theta_s - theta_r) / ((1.0 + (alpha * h)**n)**m)

def check_vg_params(vg_df: pd.DataFrame) -> None:
    """
    Sanity check on van Genuchten parameters before any calculation.
    ROSETTA tables (Schaap 2002) report log10(alpha), log10(n) and log10(Ks);
    these must be back-transformed before use. A log10 value would show up
    here as n <= 1 or alpha <= 0.
    TODO: Ks cannot be checked this way; confirm by eye it is in cm/day.
    """
    bad_n = vg_df.loc[vg_df['n'] <= 1.0, 'soil_texture_code'].tolist()
    bad_alpha = vg_df.loc[vg_df['alpha'] <= 0.0, 'soil_texture_code'].tolist()
    if bad_n:
        raise ValueError(f"DATA ERROR: VG n <= 1 for {bad_n}; VG requires "
                         f"n > 1. Is the lookup storing log10(n)?")
    if bad_alpha:
        raise ValueError(f"DATA ERROR: VG alpha <= 0 for {bad_alpha}; must "
                         f"be > 0 (1/cm). Is the lookup storing log10(alpha)?")

def prepare_horizons(soil_df: pd.DataFrame, param_df: pd.DataFrame,
                      param_names: list) -> pd.DataFrame:
    """
    Cleans the soil log and attaches soil parameters to every horizon.

    Returns one row per horizon with columns: well_id, start_depth_cm,
    stop_depth_cm, soil_texture_code, and the requested parameters
    (NaN where a texture is not in the lookup; this only raises an error
    later if a calculation actually needs those parameters).
    """
    horizons = (soil_df[['well_id', 'start_depth_cm', 'stop_depth_cm',
                         'soil_texture_code']]
                .dropna(subset=['well_id'])
                .copy())

    # Clean texture codes ONCE so every check below uses the same codes
    horizons['soil_texture_code'] = (horizons['soil_texture_code']
                                     .astype(str).str.strip())
    horizons['start_depth_cm'] = horizons['start_depth_cm'].astype(float)
    horizons['stop_depth_cm'] = horizons['stop_depth_cm'].astype(float)

    # Soil logs can contain exact duplicate horizons (e.g. rows that differ
    # only in gravel_amount_percent); keep one of each.
    horizons = horizons.drop_duplicates()

    # Attach soil parameters by texture code
    params = param_df.copy()
    params['soil_texture_code'] = (params['soil_texture_code']
                                   .astype(str).str.strip())
    available = [c for c in param_names if c in params.columns]
    horizons = horizons.merge(params[['soil_texture_code'] + available],
                              on='soil_texture_code', how='left',
                              validate='many_to_one')
    for col in param_names:
        if col not in horizons.columns:
            horizons[col] = np.nan

    warn_overlaps_and_gaps(horizons)

    # merge_asof (below) requires the horizons sorted by start depth
    return horizons.sort_values('start_depth_cm').reset_index(drop=True)

def attach_horizon(points: pd.DataFrame, horizons: pd.DataFrame,
                    depth_col: str) -> pd.DataFrame:
    """
    For every row of `points` (needs 'well_id' and a depth column in cm),
    attaches the soil horizon containing that depth:
        start_depth_cm <= depth < stop_depth_cm.
    Depths outside the soil log get NaN horizon columns.

    Uses pd.merge_asof: like a merge, but matches each depth to the horizon
    with the nearest start depth AT OR ABOVE it, within the same well.
    The original row order and index of `points` are preserved.
    """
    left = points.assign(_row=points.index).sort_values(depth_col)
    matched = pd.merge_asof(left, horizons,
                            left_on=depth_col, right_on='start_depth_cm',
                            by='well_id', direction='backward')

    # merge_asof only checks start <= depth; also require depth < stop
    outside = ~(matched[depth_col] < matched['stop_depth_cm'])
    horizon_cols = [c for c in horizons.columns if c != 'well_id']
    matched.loc[outside, horizon_cols] = np.nan

    matched = matched.set_index('_row').rename_axis(points.index.name)
    return matched.loc[points.index]

def attach_capillary_break(points: pd.DataFrame, horizons: pd.DataFrame,
                            depth_col: str) -> pd.DataFrame:
    """
    Capillary Check: for every row of `points`, adds 'break_bottom_cm', the
    bottom depth of the deepest gravel or fibrous-organic layer lying
    COMPLETELY above the water table (stop_depth_cm < depth), or NaN if there
    is none. A coarse layer above the water table breaks the hydraulic
    (capillary) connection to the surface.
    """
    breaks = (horizons.loc[horizons['soil_texture_code']
                           .isin(CAPILLARY_BREAK_CODES),
                           ['well_id', 'stop_depth_cm']]
              .rename(columns={'stop_depth_cm': 'break_bottom_cm'})
              .sort_values('break_bottom_cm'))

    if breaks.empty:
        return points.assign(break_bottom_cm=np.nan)

    # allow_exact_matches=False gives a strict "<": a break layer whose
    # bottom is exactly at the water table does not count as above it.
    left = points.assign(_row=points.index).sort_values(depth_col)
    matched = pd.merge_asof(left, breaks,
                            left_on=depth_col, right_on='break_bottom_cm',
                            by='well_id', direction='backward',
                            allow_exact_matches=False)
    matched = matched.set_index('_row').rename_axis(points.index.name)
    return matched.loc[points.index]

def require_params(rows: pd.DataFrame, names: list, method_label: str):
    """Fails loudly if any row that needs soil parameters is missing them."""
    missing = rows[names].isna()
    if missing.any().any():
        bad_codes = sorted(rows.loc[missing.any(axis=1),
                                    'soil_texture_code'].unique())
        bad_cols = list(missing.columns[missing.any()])
        raise ValueError(f"DATA ERROR: {method_label} parameter(s) {bad_cols} "
                         f"missing for soil texture(s) {bad_codes}.")

def warn_overlaps_and_gaps(horizons: pd.DataFrame) -> None:
    """Prints wells whose soil horizons overlap or leave depth gaps."""
    by_depth = horizons.sort_values(['well_id', 'start_depth_cm'])
    previous_stop = by_depth.groupby('well_id')['stop_depth_cm'].shift()

    overlap_wells = by_depth.loc[by_depth['start_depth_cm'] < previous_stop,
                                 'well_id'].unique()
    gap_wells = by_depth.loc[by_depth['start_depth_cm'] > previous_stop,
                             'well_id'].unique()
    if len(overlap_wells):
        print(f"WARNING: overlapping soil horizons for {list(overlap_wells)}; "
              f"the horizon with the deepest start depth is used.")
    if len(gap_wells):
        print(f"WARNING: gap(s) in soil log for {list(gap_wells)}; depths in "
              f"a gap are treated as outside the profile.")

def report_skipped_days(method_id: str, skipped: dict) -> None:
    """Prints one summary of well-days set to NaN, grouped by reason."""
    for reason, wells in skipped.items():
        if len(wells) == 0:
            continue
        print(f"[{method_id}] {len(wells)} well-days set to NaN: {reason}")
        for well, n_days in wells.value_counts().items():
            print(f"    {well}: {n_days} days")

# ---- Method-specific Sy functions -----

def average_sy(df_sy: pd.DataFrame, df_wells: pd.DataFrame) -> pd.DataFrame:
    """
    Calculates the average specific yield for each well 
        based on Sy for the soil texture and its thickness

    Parameters:
    df_sy: a dataframe with specific yield information for each soil texture
    df_wells: a data frame with well information including soil texture and depth
    
    Returns:
    a dataframe with the average specific yield for each well
    """

    # Set the key column as the index, select the value column, and convert to dict
    soil_sy_dict = df_sy.set_index('soil_texture')['Sy'].to_dict()

    #  Data Cleaning
    df_wells = df_wells.dropna(subset=['well_id']).copy()
    df_wells = update_wells(df_wells)

    #  Math and Calculations
    df_wells['Sy'] = df_wells['soil_texture_code'].map(soil_sy_dict)
    df_wells['thickness'] = df_wells['stop_depth_cm'] - df_wells['start_depth_cm']
    df_wells['Sy_weighted'] = df_wells['Sy'] * df_wells['thickness']


    #  Grouping and Averaging
    well_summary = df_wells.groupby('well_id')[['Sy_weighted', 'thickness']].sum()
    well_summary['average_Sy'] = well_summary['Sy_weighted'] / well_summary['thickness']

    return well_summary[['average_Sy']].reset_index()

def estimate_ET_White_profile_Sy(
    daily_df: pd.DataFrame,
    soil_df: pd.DataFrame,
    param_df: pd.DataFrame,
    param_names: list,
    sy_function,
    method_id: str,
    year: int = 2025,
    strict: bool = False,
) -> pd.DataFrame:
    """
    Shared daily workflow for White (1932) ET with a soil-profile-based Sy.

    sy_function(active, horizons) -> pd.Series of Sy, indexed like `active`.
        `active` holds the well-days that need a soil-based Sy, with the
        horizon at the midnight water table ('soil_texture_code' and its
        parameters) and 'break_bottom_cm' (capillary break) attached.

    strict : if True, missing gw_00, R_mm or S_mm raises a ValueError
             (original Duke behaviour); if False, ET is set to NaN.
    """
    if 'gw_00' not in daily_df.columns:
        raise ValueError("DATA ERROR: daily groundwater data lacks 'gw_00'.")

    # Create clean copies and filter to the requested year
    df = daily_df.copy()
    df['date'] = pd.to_datetime(df['date'])
    df = df[df['date'].dt.year == year].copy()
    df = df.sort_values(by=['well_id', 'date']).reset_index(drop=True)

    # Get R and S for White WTF (smoothing happens here if SMOOTH = True)
    df = calculate_storage_recharge(df)

    # Soil log with parameters attached to every horizon (built ONCE, instead
    # of filtering the soil table on every day, which was a main slowdown)
    horizons = prepare_horizons(soil_df, param_df, param_names)

    # Convert units from mm to cm (below the ground surface)
    df['wt_cm'] = df['gw_00'] / 10.0
    df['Sy_star'] = np.nan
    df['ET_gw_mm'] = np.nan

    # Ensure groundwater depth exists before calculating
    missing_gw = df['wt_cm'].isna()
    if strict and missing_gw.any():
        first = df[missing_gw].iloc[0]
        raise ValueError(f"DATA ERROR: Missing groundwater depth (gw_00) for "
                         f"well '{first['well_id']}' on {first['date'].date()}.")

    # ---------------------------------------------------------------------
    # STANDING WATER CHECK (Negative or Zero Depth)
    # If the water table is at or above the ground surface, bypass the soil
    # mechanics and set ET directly to PET or NaN.
    # TODO: Address two questions:
    # 1. Is it valid to assume that ET = PET when there is standing water?
    #    Some plants may close stomata in response to flooding; unclear of
    #    the extent. Some sedges have adaptations, but MH and Willow?
    # 2. If WTD is 0 at midnight, is it fair to assume ET = PET all day?
    # ---------------------------------------------------------------------
    standing = df['wt_cm'] <= 0.0
    for i in df.index[standing]:   # loops over standing-water days only
        et, sy = estimate_stand_water_et(df.loc[i], USE_PET_IF_STAND_WATER)
        df.loc[i, ['ET_gw_mm', 'Sy_star']] = [et, sy]

    # Skip if no soil profile data is available for this well
    no_log = ~df['well_id'].isin(horizons['well_id'])

    # Find the horizon containing the water table at midnight, for all
    # remaining well-days at once. Skip if the water table sits outside the
    # defined soil profile.
    # TODO: Why only consider the single horizon at midnight?
    #       (White_VG_slice methods consider all horizons above the WT.)
    active = df.loc[~missing_gw & ~standing & ~no_log]
    active = attach_horizon(active, horizons, 'wt_cm')
    outside = active['soil_texture_code'].isna()
    outside_wells = active.loc[outside, 'well_id']
    active = active[~outside]
    active = attach_capillary_break(active, horizons, 'wt_cm')

    if strict:
        # As in the original Duke code, R and S are required for mineral soil
        needs_rs = ~active['soil_texture_code'].isin(FIXED_SY_CODES.keys())
        bad = active[needs_rs & (active['R_mm'].isna() |
                                 active['S_mm'].isna())]
        if not bad.empty:
            raise ValueError(f"DATA ERROR: Missing recharge (R_mm) or storage "
                             f"(S_mm) for well '{bad.iloc[0]['well_id']}' "
                             f"on {bad.iloc[0]['date'].date()}.")

    if not active.empty:
        # METHOD-SPECIFIC STEP: specific yield from the soil profile
        sy = sy_function(active, horizons)

        # Convert the observed storage and recharge signals into a physical
        # water depth using the specific yield (White 1932): ET = Sy * (R + S)
        # JN 11/26/26 Do not overwrite negative ET here; filter all methods
        #             later. Also do not cap ET at PET here.
        df.loc[active.index, 'Sy_star'] = sy
        df.loc[active.index, 'ET_gw_mm'] = sy * (active['R_mm'] +
                                                 active['S_mm'])

    report_skipped_days(method_id, {
        "missing midnight groundwater depth (gw_00)":
            df.loc[missing_gw, 'well_id'],
        "no soil profile for well":
            df.loc[~missing_gw & ~standing & no_log, 'well_id'],
        "water table outside the soil profile": outside_wells,
    })

    df['method_id'] = method_id
    return df[WHITE_OUTPUT_COLUMNS]

def sy_duke(active: pd.DataFrame,
                     horizons: pd.DataFrame = None) -> pd.Series:
    """
    Specific yield from Duke (1972) Eq. 8, using Brooks-Corey (1964)
    parameters (Rawls et al. 1982) of the single horizon containing the
    midnight water table:

        Sy = (phi - Sr) * [1 - (ha_eff / d)^lambda]

    Includes a capillary truncation for overlying gravel (GR) and fibrous
    organic (HOF) layers. `horizons` is unused (shared signature).
    """
    wt_depth_cm = active['wt_cm']

    # GRAVEL / ORGANIC REGIME: the water table is inside a GR, HO or HOF
    # layer, which cannot hold a capillary fringe. Fixed Sy; bypasses Duke.
    # TODO: P1, include HO and HOF in "active gravel" mode??
    # TODO: Check Sy assignment for GR, HO. We do not have Brooks-Corey (1964)
    #       params for these, so use fixed values (top of file).
    #       Note that in soil profile logs, GR assignment seems reasonable.
    fixed_sy = active['soil_texture_code'].map(FIXED_SY_CODES)
    is_mineral = fixed_sy.isna()

    # MINERAL SOIL REGIME: unsaturated zone drainage (Duke 1972)
    # TODO: we use geometric means from Rawls and Brakensiek (1989) Table III.
    #       Should we also test the arithmetic means (ha_cm_arithmetic,
    #       lambda_arithmetic in duke_lookup.csv)? Sensitivity analysis?
    require_params(active[is_mineral], DUKE_PARAM_NAMES, "Duke")

    # phi (Porosity): total volume fraction of soil pores.
    # Sr (residual saturation): fraction of the soil's void space occupied by
    #     the immobile wetting phase (water drained relative to a water
    #     table, in equilibrium).
    #     WARNING: Sr is not SR. SR (specific retention) = fraction of the
    #     soil's BULK volume held by capillary/matric tension.
    # ha_cm (air-entry or bubbling pressure head): approx. the capillary head
    #     when the air phase first becomes continuous.
    # lambda: pore-size distribution index; controls how fast water drains
    #     as tension increases.

    # max_sy: the maximum water the soil can release if drained completely
    #         by gravity. NOTE: SR in Duke (1972) = Sr in Rawls (re-check?)
    max_sy = active['phi'] - active['Sr']

    # Effective air-entry pressure head (ha_eff). If gravel sits above the
    # water table, the capillary fringe stops at the gravel boundary, so we
    # shrink the air-entry pressure to match the available vertical space.
    # Otherwise, assume air-entry pressure head = capillary fringe thickness.
    has_break = active['break_bottom_cm'].notna()
    dist_to_gravel = (wt_depth_cm - active['break_bottom_cm']).clip(lower=0.0)
    ha_eff = active['ha_cm'].where(~has_break,
                                   np.minimum(active['ha_cm'], dist_to_gravel))

    # Duke (1972) Eq. 8: Sy[1 - (Pb/gamma*H)^lambda],
    # where Pb/gamma = bubbling pressure head
    depth_factor = 1.0 - (ha_eff / wt_depth_cm) ** active['lambda']

    # KLS 12/01/26 Floor at 0 to prevent negative Sy (and ET sign flips)
    sy_mineral = (max_sy * depth_factor).clip(lower=0.0)

    # Fixed Sy for gravel/organic rows, Duke Sy for mineral soil rows
    return fixed_sy.where(~is_mineral, sy_mineral)

def sy_vg(active: pd.DataFrame,
                   horizons: pd.DataFrame = None) -> pd.Series:
    """
    van Genuchten (1980) analog of the Duke (1972) method: Sy from the
    single horizon containing the midnight water table, assuming the whole
    unsaturated column above it has that horizon's properties.

    For a homogeneous column in hydrostatic equilibrium, the drop in water
    content from the water table to the top of the column gives:

        Sy = theta_s - theta(H)

    where H (cm) = height of the unsaturated column above the water table,
    i.e. depth to the water table, or distance to an overlying capillary
    break. This is the same form as Duke Eq. 8, which uses Brooks-Corey
    theta(h) instead of van Genuchten theta(h). `horizons` is unused.
    """
    # GRAVEL / ORGANIC REGIME: same fixed Sy as the Duke method
    fixed_sy = active['soil_texture_code'].map(FIXED_SY_CODES)
    is_mineral = fixed_sy.isna()
    require_params(active[is_mineral], VG_RETENTION_NAMES, "van Genuchten")

    # Top of the connected unsaturated column: the ground surface, or the
    # bottom of an overlying capillary break (gravel / fibrous organic).
    top_cm = active['break_bottom_cm'].fillna(0.0)
    column_height_cm = active['wt_cm'] - top_cm

    # Water content at the top of the column (suction = column height)
    theta_top = calculate_vg_theta(column_height_cm,
                                   active['theta_r'], active['theta_s'],
                                   active['alpha'], active['n'])
    sy_mineral = (active['theta_s'] - theta_top).clip(lower=0.0)

    return fixed_sy.where(~is_mineral, sy_mineral)

def vg_slice_table(active: pd.DataFrame,
                   horizons: pd.DataFrame,
                   kinematic: bool = False,
                   observation_time_days: float = 1.0,
                   fixed_sy_by_code: dict = None,
                   legacy_slices: bool = False) -> pd.DataFrame:
    """
    Builds a table with ONE ROW PER 1-cm SLICE for every well-day in
    `active` (needs 'well_id', 'wt_cm', 'break_bottom_cm'), and the water
    released by each slice for a 1 cm water table drop:

        water released = [theta(h) - theta(h + 1)] * slice thickness

    where h = height of the slice above the water table (suction head,
    hydrostatic equilibrium). Before the drop, a slice h cm above the water
    table holds theta(h); after the water table drops 1 cm, the same slice
    is h + 1 cm above it and holds theta(h + 1). Each slice uses the van
    Genuchten parameters of its OWN horizon, so layered soils are handled.

    Sums 'water_cm' over the slices of a well-day gives Sy for that day
    (see sy_vg_slices). The table is also useful on its own for diagnosis,
    e.g. which slices and horizons control Sy on a day with an ET spike.

    kinematic : if True, scale each slice by the fraction that can drain
                within observation_time_days, using Ks (see below).
    fixed_sy_by_code : fixed Sy for GR/HO/HOF (default FIXED_SY_CODES).
                To reproduce the previous code use
                {'GR': 0.20, 'HO': 0.15, 'HOF': 0.15}.
    legacy_slices : if True, reproduce the previous slice placement
                (left edge of slices at integer offsets from the top).
                Default False uses slices stacked upward from the water table
                and evaluated at their midpoints (more accurate, aligned with
                the water table).
    """
    # if not defined as method param, then assign global variable
    fixed_sy_by_code = fixed_sy_by_code or FIXED_SY_CODES

    # Set the top boundary for integration. If a capillary break exists,
    # only integrate from the bottom of the break; otherwise from the surface.
    days = active[['well_id', 'wt_cm']].copy()
    days['top_cm'] = active['break_bottom_cm'].fillna(0.0)

    # --- 1. Divide the column into slices, from the top boundary down to
    #        the newly dropped water table at depth wt + 1 ---
    # Repeat each well-day row once per slice, then number the slices
    # 0, 1, 2, ... within each day.
    n_slices = np.ceil(days['wt_cm'] + 1.0 - days['top_cm']).astype(int)
    slices = days.loc[days.index.repeat(n_slices.to_numpy())].copy()
    slices['k'] = slices.groupby(level=0).cumcount()
    slices = slices.rename_axis('day_row').reset_index()

    d = slices['wt_cm']
    if legacy_slices:
        # Previous code: slices of 1 cm starting at the top boundary, each
        # evaluated at its upper (shallow) edge.
        slices['z_cm'] = slices['top_cm'] + slices['k']
        slices['thickness_cm'] = 1.0
        # The slice "at the water table" (z >= d) is the 1-cm drop zone
        slices['drop_zone_cm'] = np.where(slices['z_cm'] >= d, 1.0, 0.0)
    else:
        # Slices stacked upward from the dropped water table (d + 1), so the
        # first slice is exactly the 1-cm drop zone [d, d+1]. The top slice
        # may be thinner than 1 cm. Each slice is evaluated at its midpoint.
        slice_bottom_cm = d + 1.0 - slices['k']
        slice_top_cm = np.maximum(slice_bottom_cm - 1.0, slices['top_cm'])
        slices['thickness_cm'] = slice_bottom_cm - slice_top_cm
        slices['z_cm'] = 0.5 * (slice_bottom_cm + slice_top_cm)
        # Portion of each slice inside the drop zone [d, d+1]
        slices['drop_zone_cm'] = (np.minimum(slice_bottom_cm, d + 1.0) -
                                  np.maximum(slice_top_cm, d)).clip(lower=0.0)

    # --- 2. Identify which soil horizon each slice falls into ---
    # (slices outside the soil log get NaN and contribute 0)
    slices = attach_horizon(slices, horizons, 'z_cm')
    inside = slices['soil_texture_code'].notna()

    # --- 3. Gravel / organic slices (fixed Sy, no VG parameters) ---
    # Only the part of these layers inside the 1-cm drop zone drains.
    # Slices above the water table are treated as already drained (0).
    # TODO: HO above the WT contributes 0 but is not a capillary break; OK?
    fixed_sy = slices['soil_texture_code'].map(fixed_sy_by_code)
    is_fixed = inside & fixed_sy.notna()
    slices['water_fixed_cm'] = np.where(
        is_fixed, fixed_sy * slices['drop_zone_cm'], 0.0)

    # --- 4. Mineral soil slices: van Genuchten equilibrium drainage ---
    is_soil = inside & ~is_fixed
    require_params(slices[is_soil], VG_RETENTION_NAMES, "van Genuchten")
    vg = [slices['theta_r'], slices['theta_s'], slices['alpha'], slices['n']]

    # Suction head and moisture content BEFORE the 1 cm water table drop
    # (h <= 0, at or below the water table, is saturated).
    slices['h_current_cm'] = d - slices['z_cm']
    slices['theta_current'] = calculate_vg_theta(slices['h_current_cm'], *vg)

    # Suction head and moisture content AFTER the 1 cm water table drop
    slices['h_dropped_cm'] = (d + 1.0) - slices['z_cm']
    slices['theta_dropped'] = calculate_vg_theta(slices['h_dropped_cm'], *vg)

    # Water released by each slice (cm) if given infinite time to drain
    # (the equilibrium, or "ultimate", value)
    slices['water_ultimate_cm'] = np.where(
        is_soil,
        np.maximum(slices['theta_current'] - slices['theta_dropped'], 0.0)
        * slices['thickness_cm'],
        0.0)

    # --- 5. Optional kinematic drainage-time correction ---
    if kinematic:
        # Ensure saturated hydraulic conductivity (Ks, cm/day) exists.
        require_params(slices[is_soil], ['Ks'], "van Genuchten (Ks)")

        # Characteristic drainage time of each slice: t_c = water / Ks.
        # Scale each slice by the fraction that can drain within the
        # observation window: 1 - exp(-t / t_c).
        # CAUTION: this correction is not derived from Richards' equation,
        # uses Ks rather than unsaturated K(theta), and depends on the
        # slice thickness. Treat as a sensitivity case, not a result.
        with np.errstate(divide='ignore', invalid='ignore'):
            fraction = -np.expm1(-observation_time_days * slices['Ks'] /
                                 slices['water_ultimate_cm'])
        can_drain = (is_soil & (slices['Ks'] > 0) &
                     (slices['water_ultimate_cm'] > 0))
        slices['fraction_drained'] = np.where(can_drain, fraction, 0.0)
        water_soil_cm = slices['water_ultimate_cm'] * slices['fraction_drained']
    else:
        water_soil_cm = slices['water_ultimate_cm']

    # Total water released by each slice (cm) for a 1 cm water table drop
    slices['water_cm'] = slices['water_fixed_cm'] + water_soil_cm
    return slices

def sy_vg_slices(active: pd.DataFrame, 
                 horizons: pd.DataFrame,
                 **slice_options) -> pd.Series: # TODO: What is **slice_options
    """
    Sy for each well-day = total water released by all of its slices (cm)
    per 1 cm water table drop, bounded between physically possible limits
    (0 to 1). See vg_slice_table for the physics and options.

    As an approximation, the daily water table fall is treated as a series
    of equilibrium profiles (quasi-equilibrium). Without the kinematic
    option, the result is the equilibrium Sy, an upper bound on the water
    released.
    """
    slices = vg_slice_table(active, horizons, **slice_options)
    sy = slices.groupby('day_row')['water_cm'].sum()
    return sy.reindex(active.index, fill_value=0.0).clip(0.0, 1.0)


def vg_sy_for_depths(points: pd.DataFrame, soil_df: pd.DataFrame,
                     vg_df: pd.DataFrame, return_slices: bool = False,
                     **slice_options):
    """
    Slice-integrated VG Sy for any set of (well_id, wt_cm) pairs, outside the
    daily ET workflow. Uses:
      - Sy-vs-depth curves: pass a depth grid for each well.
      - Diagnosing a spike: pass the well and its midnight depth that day,
        with return_slices=True to see each slice's contribution.
    """
    check_vg_params(vg_df)
    horizons = prepare_horizons(soil_df, vg_df, VG_PARAM_NAMES)
    pts = points[['well_id', 'wt_cm']].reset_index(drop=True)
    pts = attach_capillary_break(pts, horizons, 'wt_cm')
    slices = vg_slice_table(pts, horizons, **slice_options)
    # TODO: Explain this line
    sy = (slices.groupby('day_row')['water_cm'].sum()
          .reindex(pts.index, fill_value=0.0).clip(0.0, 1.0))
    result = pts.assign(Sy=sy)
    return (result, slices) if return_slices else result

def get_composite_sy_kinematic(wt_depth_cm, well_horizons, vg_lookup, observation_time_days=1.0):
    """
    Numerically integrates the soil column over a fixed control volume to calculate 
    the effective specific yield (Sy) for a 1 cm water table drop. 
    
    As an approximation, the calculation assumes the daily water table fall 
    is a series of equilibrium profiles.
    
    This applies a kinematic drainage correction to account for 
    slow-draining soils based on their saturated hydraulic conductivity (Ks).
    """
    # A water table above the ground surface means open water, 
    # which has a specific yield of 0 for soil modeling purposes.
    if wt_depth_cm <= 0:
        return 0.0
        
    # Capillary Check: Determine if a gravel or open hole layer breaks the capillary rise. 
    # Any coarse layer completely above the water table will break the hydraulic connection.
    gravel_above = well_horizons[
        (well_horizons['stop_depth_cm'] < wt_depth_cm) & 
        (well_horizons['soil_texture_code'].isin(['GR', 'HOF']))
    ]
    
    # Set the top boundary for integration. 
    # If a capillary break exists, only integrate from the bottom of the break.
    top_integration_boundary = gravel_above['stop_depth_cm'].max() if not gravel_above.empty else 0.0
    
    total_effective_sy = 0.0
    
    # Divide the soil column into 1 cm slices 
    # from the top integration boundary down to the newly dropped water table.
    slices = np.arange(top_integration_boundary, wt_depth_cm + 1.0, 1.0)
    
    for z in slices:
        # Identify which soil horizon the current 1 cm slice falls into.
        layer = well_horizons[
            (well_horizons['start_depth_cm'] <= z) & 
            (well_horizons['stop_depth_cm'] > z)
        ]
        if layer.empty:
            continue
            
        texture_code = str(layer.iloc[0]['soil_texture_code']).strip()
        
        if texture_code in ['GR']:
            # For each GRAVEL soil texture layer,
            # only the 1 cm slice directly at the water table actually drains.
            # All slices above it are already dry and contribute 0.0.
            if z >= wt_depth_cm:
                total_effective_sy += 0.20 # TODO: what is the basis for this number?
            continue
        
        if texture_code in ['HO', 'HOF']:
            if z >= wt_depth_cm:
                total_effective_sy += 0.15 # TODO: what is the basis for this number?
            continue

        # Ensure the soil texture exists in the van Genuchten lookup table to avoid silent failures.
        if texture_code not in vg_lookup:
            raise KeyError(f"DATA ERROR: Soil code '{texture_code}' not in lookup.")
            
        params = vg_lookup[texture_code]
        
        # Calculate the suction (matric) head and resulting moisture content 
        # before the 1 cm water table drop.
        h_current = wt_depth_cm - z 
        theta_current = calculate_vg_theta(
            h_current, params['theta_r'], params['theta_s'], params['alpha'], params['n']
        )
        
        # Calculate the suction head and resulting moisture content 
        # after the 1 cm water table drop.
        # TODO: What is suction head? 
        h_dropped = (wt_depth_cm + 1.0) - z
        theta_dropped = calculate_vg_theta(
            h_dropped, params['theta_r'], params['theta_s'], params['alpha'], params['n']
        )
        
        # The theoretical maximum specific yield 
        # if the soil is given infinite time to drain completely.
        sy_ultimate = max(0.0, theta_current - theta_dropped)
        
        # Ensure saturated hydraulic conductivity (Ks) exists 
        # Use to scale the drainage time.
        if 'Ks' not in params or pd.isna(params['Ks']):
            raise KeyError(f"DATA ERROR: 'Ks' (Conductivity) is missing for soil texture '{texture_code}' in van_genuchten_lookup.")
        ks_cm_day = params['Ks']
        
        if ks_cm_day > 0 and sy_ultimate > 0:
            # Calculate the characteristic drainage time for this specific 1 cm slice of soil.
            t_c = (sy_ultimate * 1.0) / ks_cm_day 
            
            # Scale the ultimate specific yield based on how much water 
            # can physically drain within the 24-hour observation window.
            sy_effective = sy_ultimate * (1.0 - np.exp(-observation_time_days / t_c))
        else:
            sy_effective = 0.0
            
        total_effective_sy += sy_effective
        
    # Ensure the final composite Sy remains bounded between physically possible limits (0 to 1).
    return max(0.0, min(total_effective_sy, 1.0))

# ---- ET Calculation Functions ----

def estimate_stand_water_et(
    row: pd.Series,
    use_pet: USE_PET_IF_STAND_WATER,
) -> tuple[float, float]:
    """
    Handle a (midnight) groundwater level at or above the ground 

    Parameters
    ----------
    row : pd.Series
        Daily record. When USE_PET_IF_STAND_WATER is True, 
        it must contain 'PET_well_mm_day'
        or  'station_PET_mm_day', as produced by get_PET_to_gw().
    use_pet : bool
        If True, use well PET, falling back to station PET.
        If False, leave ET unestimated.

    Returns
    -------
    tuple[float, float]
        (daily_et_mm, sy_star)

        sy_star is NaN because neither soil-yield method is evaluated in
        this branch. NaN ET means "not estimated", not zero ET.
    """
    if not use_pet:
        return np.nan, np.nan

    well_pet = row["PET_well_mm_day"]
    station_pet = row.get("PET_station_mm_day", np.nan)

    if pd.notna(well_pet):
        return well_pet, np.nan

    if pd.notna(station_pet):
        return station_pet, np.nan

    raise ValueError(
        f"Missing well and station PET for well '{row['well_id']}' "
        f"on {row['date'].date()} when gw_00 <= 0."
    )


def estimate_ET_White_constant_Sy(daily_df) -> pd.DataFrame:
    """
    Calculates ET in mm/day
        for each well in subdaily groundwater logger data
        uses White (1932) WTF equation: ET = Sy * (R + S)
        with a constant Sy (0.04) for all wells, 
        SY_STAR = center of sand, silt and clay in Loheide et al 2005 Fig 10

    Parameters: daily groundwater dataframe with gw level at 0h, 4h, 24h
    
    Returns:
    populated "ET estimate" dataframe
    """
    METHOD_ID = "White_constantSy"
    
    df = daily_df.copy()
    
    df = calculate_storage_recharge(df)
    
    # Set constants for this method
    df["Sy_star"] = SY_STAR
    df["method_id"] = METHOD_ID
    
    # Calculate daily ET
    df["ET_gw_mm"] = df["Sy_star"] * (df["R_mm"] + df["S_mm"])
    df["ET_gw_mm"] = df["ET_gw_mm"] 
    
    # JN 11/26/26 redundant, already updated wells
    # Validate/correct well_ids
    #df = update_wells(df)

    return df[
        [
            "date",
            "doy",
            "year",
            "well_id",
            "ET_gw_mm",
            "R_mm",
            "S_mm",
            "Sy_star",
            "method_id",
            "gw_00"
        ]
    ].dropna()

def estimate_ET_White_wavg_Sy(
        daily_df: pd.DataFrame,
        sy_df: pd.DataFrame
) -> pd.DataFrame:
    """
    Calculate ET_g in mm/day using White (1932) equation ET = Sy * (R + S)
        on each well in subdaily groundwater logger data

    Sy for each well is a weighted
        average based on soil profile field data and Sy* estimates from 
        Loheide et al (2005) Fig 10 (or is it 8?)

    Parameters:
    daily_df: daily groundwater dataframe with gw levels at key times
    sy_df: A dataframe with specific yield information for each soil texture
    
    Returns:
    populated "ET estimate" dataframe
    """
    METHOD_ID = "White_wavg"
    
    df = daily_df.copy()

    #   ---- ET CALCULATIONS ----
    df = calculate_storage_recharge(df)
    # Set constants for this method
    df["method_id"] = METHOD_ID

    # Create the dictionary from the corrected dataframe
    sy_lookup = sy_df.set_index('well_id')['average_Sy'].to_dict()

    # Map the dictionary to the main daily dataframe
    df["Sy_star"] = df['well_id'].map(sy_lookup)

    # Calculate daily ET
    df["ET_gw_mm"] = df["Sy_star"] * (df["R_mm"] + df["S_mm"])

    return df[
        [
            "date",
            "doy",
            "year",
            "well_id",
            "ET_gw_mm",
            "R_mm",
            "S_mm",
            "Sy_star",
            "method_id",
            "gw_00"
        ]
    ].dropna()

def estimate_ET_White_Duke_Sy(daily_df: pd.DataFrame, 
                              soil_df: pd.DataFrame,
                              rawls_df: pd.DataFrame,
                              year: int = 2025
) -> pd.DataFrame:
    """
    ET_g (mm/day) via White (1932) with Sy from Duke (1972) Eq. 8 and
    Brooks-Corey (1964) parameters from Rawls et al. (1982), based on the
    single horizon at the midnight water table. Includes a capillary
    truncation check for overlying gravel (GR) and fibrous organic (HOF).

    Fails loudly (ValueError) on missing gw_00, R_mm, S_mm or soil params.
    Standing water: see estimate_stand_water_et and USE_PET_IF_STAND_WATER.
    """
    # TODO: should calculate_short_deployment_white_vars() be applied here,
    #       or in calculate_storage_recharge() for all methods?
    return estimate_ET_White_profile_Sy(
        daily_df, soil_df, rawls_df, DUKE_PARAM_NAMES,
        sy_function=sy_duke,
        method_id="White_Duke", year=year, strict=True)

def OLD_estimate_ET_White_Duke_Sy(
    daily_df: pd.DataFrame, 
    soil_df: pd.DataFrame, 
    rawls_df: pd.DataFrame,
    #pet_df: pd.DataFrame,
    #station_PET_df: pd.DataFrame = None,
    year: int = 2025,
    #use_pet = USE_PET_IF_STAND_WATER,
) -> pd.DataFrame:
    """
    Calculates ET_g in mm/day using a modified White (1932) method;
    Uses Duke (1972) and Brooks-Corey (1964) equations for Sy_a,
    actual specific yield. 
    
    Soil parameters for B-C based on single horizon of water table at midnight
    
    Includes a capillary truncation check for overlying gravel layers ('GR').
    
    Option if use_pet is true: If the water table is inside the 
    effective capillary fringe, the White method is bypassed and ET 
    is set to equal atmospheric PET.
    NOTE: set to FALSE for now to aid assessment of different ET methods;
          may not work if use_pet is false. 
          JN trying to refactor, but low priority.
    
    If any required data is missing
    (e.g. soil horizons, water table, PET, or recharge parameters)
    the script will crash and raise a ValueError
    
    Parameters:
    daily_df: daily groundwater dataframe with gw levels at key times
    soil_df: A dataframe with soil texture profile for each well
    
    Returns:
    populated "ET estimate" dataframe
    """
    METHOD_ID = "White_Duke"
    
    # Create clean copies
    soil_clean = soil_df.copy()
    df = daily_df.copy()
    df['date'] = pd.to_datetime(df['date'])
    df = df[df['date'].dt.year == year].copy()
    df = df.sort_values(by=['well_id', 'date'])
   
    # Get R and S for White WTF
    df = calculate_storage_recharge(df)
    
    # TODO: should this be calculated in storage_recharge function rather
    # than a separate call each time? Or is it specific to Duke calcs? and 
    # if so, why?
    # df = calculate_short_deployment_white_vars(df)
    
    # if use_pet:
    #     df = add_PET_to_gw(df, pet_df, station_PET_df, year)

    # Create dictionary lookup for B-C params from Rawls et al (1982)
    rawls_lookup =(rawls_df.set_index('soil_texture_code')
                           .to_dict(orient='index'))
    
    # Store calculated values
    calculated_sy_list = []
    calculated_et_list = []      

    # Loop through each daily groundwater record
    for _, row in df.iterrows():
        current_well = row['well_id']
        current_date = row['date'].date()
        
        # Ensure groundwater depth exists before calculating
        if 'gw_00' not in row or pd.isna(row['gw_00']):
            raise ValueError(f"DATA ERROR: Missing groundwater depth (gw_00) "
                             f"for well '{current_well}' on {current_date}.")
            
        # Groundwater depth at midnight is stored in mm in 'gw_00'. 
        # Convert to cm to match soil depths.
        wt_depth_cm = row['gw_00'] / 10.0
        
        # ---------------------------------------------------------
        # STANDING WATER CHECK (Negative or Zero Depth)
        # ---------------------------------------------------------
        # If the water table is at or above the ground surface, 
        # bypass the soil mechanics and set ET directly to PET or NAN.
        #
        # TODO: Address two questions:
        # 1. Is it valid to assume that ET=PET when standing water?
        # Some plants may close stomata in response to flooding,
        # unclear of the extent. Some sedges have adaptations, but MH and Willow?
        # 2. If WTD is 0 at midnight, 
        #   is it fair to assume ET=PET for the whole day?    
        if wt_depth_cm <= 0.0:
            
            daily_et, layer_sy = estimate_stand_water_et(row,
                                                         USE_PET_IF_STAND_WATER)
            
            # Append the results and skip to the next day
            calculated_sy_list.append(layer_sy)
            calculated_et_list.append(daily_et)            
            continue
        # ---------------------------------------------------------

        # Filter the soil survey to find horizons belonging to ONLY this well
        well_horizons = soil_clean[soil_clean['well_id'] == current_well].copy()
        
        # Skip if no soil profile data is available for this well.
        if well_horizons.empty:
            print(f"DATA ERROR: No soil horizon for well '{current_well}'.")
            # Append NaNs and continue to the next day
            calculated_sy_list.append(np.nan)
            calculated_et_list.append(np.nan)
            continue

        # Find the horizon containing the water table at midnight
        # TODO: Why only consider single horizon at midnight?
        active_horizon = well_horizons[
            (well_horizons['start_depth_cm'] <= wt_depth_cm) & 
            (well_horizons['stop_depth_cm'] > wt_depth_cm)
        ]

        if active_horizon.empty:
            print(
                f"DATA ERROR: Midnight water table depth ({wt_depth_cm} cm) "
                f"for well '{current_well}' on {current_date} "
                f"falls outside the soil logs. Cannot calc Sy. Skipping day."
            )
            # Append NaNs to keep lists the same length as the DataFrame
            calculated_sy_list.append(np.nan)
            calculated_et_list.append(np.nan)
            
            # skip to the next day in the loop
            continue

        # Extract the single row as a Series and get texture code
        horizon = active_horizon.iloc[0]
        texture_code = str(horizon['soil_texture_code']).strip()

        # Capillary Truncation Check: Find any gravel sitting ABOVE the active water table.
        # Gravel has pores too large to support a capillary fringe, acting as a hydraulic barrier.
        # TODO: Check sy assignment for GR, HO. We do not have Corey-Brooks (1964) param definitions,
        #       so we're assigning Sy = 0.23 for now. What should it be?
        #       Note that in soil profile logs, GR assignment seems reasonable, checked twice.
        gravel_above = well_horizons[
            (well_horizons['stop_depth_cm'] < wt_depth_cm) & 
            (well_horizons['soil_texture_code'].isin(['GR', 'HOF']))
        ]

        # Get Parameters to Set Effective Air-Entry Pressure (ha)
        # TODO: P1! Evidence that HO cannot hold a capillary fringe? But otherwise
        #       don't have Rawls params for HO. Need a solution!

        if texture_code in ['GR', 'HO', 'HOF']:
            # The water table is currently inside a gravel layer. 
            # Gravel cannot hold a capillary fringe above the water table.
            # TODO: P1, Include HO and HOF in "active gravel" mode??
            is_gravel_active = True
            ha_eff = 0.0
            # TODO: for GR and HO use consistent Sy for all ET calc methods
            #       as defined in a shared sy_lookup table (sy_data_filepath)
            #       with a generic method for retrieving,
            #       or set at top of file, SY_GRAVEL, SY_HO
            if texture_code == 'GR': 
                layer_sy = SY_GRAVEL # Defined at top of file
            elif texture_code == 'HOF': 
                layer_sy = SY_HOF
            elif texture_code == 'HO': 
                layer_sy = SY_HO
        else:
            is_gravel_active = False

            if texture_code not in rawls_lookup:
                raise ValueError(f"DATA ERROR: Soil texture '{texture_code}' "
                                 f"for well '{current_well}' "
                                 f"not in Duke lookup.")
            
            # TODO: we are using geometric mean from Rawls and Brakensiek (1989)
            #       Table III, but should we also test the arithmetic mean? 
            #       JN added arithmetic means to Duke_lookup.csv, 
            #       See ha_cm_arithmetic, lambda_arithmetic. Code this option,
            #       Does it give more reasonable Sy and ET estimates? 
            #       Should we do a sensitivity analysis?
            # Get params per soil texture
            params = rawls_lookup[texture_code]
            
            try:
                # Physical Soil Parameters (from Rawls)
                # phi (Porosity): The total volume fraction of soil pores.
                phi = params['phi']
                
                # Sr (residual saturation): fraction of the soil’s void space 
                #                           occupied by immobile wetting phase
                #                           (water has drained relative
                #                            a water table, in equilibrium)
                sr = params['Sr']
                
                # WARNING Note: Sr is not SR.
                # SR (specific retention):  fraction of soil's bulk volume 
                #                           occupied by immobile wetting phase,
                #                           held by capillary/matric tension.
                
                # ha_cm (Air-entry or bubble pressure): approx. the capillary
                #       head pressure when air phase first becomes continuous.
                ha_cm = params['ha_cm']
                
                # lam (Lambda): Pore-size distribution index; controls
                #               how fast water drains as tension increases.
                lam = params['lambda']
                
            except KeyError as missing_key:
                raise ValueError(f"DATA ERROR: Duke parameter {missing_key} "
                                 f"missing for soil texture '{texture_code}'.")
                
            # max_sy: The absolute maximum water the soil can release 
            #         if drained completely by gravity.
            #         NOTE: SR in Duke (1972) = Sr in Rawls (re-check?)
            max_sy = phi - sr

            # Calculate Effective Air-Entry Pressure Head (ha_eff)
            # If gravel sits above the water table, the capillary fringe stops at the gravel boundary.
            # We shrink the air-entry pressure to match the available vertical space.
            if not gravel_above.empty:
                gravel_bottom_cm = gravel_above['stop_depth_cm'].max()
                dist_to_gravel = wt_depth_cm - gravel_bottom_cm
                ha_eff = min(ha_cm, max(0.0, dist_to_gravel))
            else:
                # Assume air entry pressure head = capillary fringe thickness above the WT
                ha_eff = ha_cm

        # Calculate Specific Yield and ET
        
        if is_gravel_active:
            # GRAVEL REGIME: No capillary rise, fixed Sy. 
            # Bypasses PET and Duke's equation entirely.
            daily_et = layer_sy * (row["R_mm"] + row["S_mm"])
            
        # elif wt_depth_cm <= ha_eff:
        #     # REGIME 1: Normal soil saturated to surface
        #     # TODO: Soil only saturated to surface if wt_depth_cm <= 0
        #     #       Otherwise,if wt_depth_cm <= ha_eff,
        #     #       Would Sy be 0 or Sy_a?
        #     #       Should be based on soil texture in delta_z,
        #     #       the profile within change in WT depth + h_eff for day?
        #     layer_sy = 0.0
            
        #     pet_val = row['PET_mm_day'] if 'PET_mm_day' in row else pd.NA
        #     station_pet_val = row['station_PET_mm_day'] if 'station_PET_mm_day' in row else pd.NA
            
        #     if pd.notna(pet_val):
        #         daily_et = pet_val
        #     elif pd.notna(station_pet_val):
        #         daily_et = station_pet_val
        #     else:
        #         raise ValueError(
        #             f"DATA ERROR: Missing both local and station PET data for well '{current_well}' "
        #             f"on {current_date} during a surface-saturated event."
        #         )
                
        else:
            # REGIME 2: Mineral soil with unsaturated zone drainage
            if 'R_mm' not in row or pd.isna(row['R_mm']) or 'S_mm' not in row or pd.isna(row['S_mm']):
                raise ValueError(
                    f"DATA ERROR: Missing recharge (R_mm) or storage (S_mm) for well '{current_well}' on {current_date}."
                )
                
            # Apply Duke (1972) Equation 8:
            # Sy[1-(Pb/gamma*H)^lambda] where Pb/gamma = bubbling pressure head
            depth_factor = 1.0 - ((ha_eff / wt_depth_cm) ** lam)
            # KLS 12/01/26 Fix to correct negative ET calc
            layer_sy = max(0.0, max_sy * depth_factor)
            daily_et = layer_sy * (row["R_mm"] + row["S_mm"])


        # JN 11/26/26 Move to a more generalized validation function for all ET calcs
        # --- NEW CHECK: Calculated ET vs PET ---
        # pet_val = row['PET_mm_day'] if 'PET_mm_day' in row else pd.NA
        # station_pet_val = row['station_PET_mm_day'] if 'station_PET_mm_day' in row else pd.NA
        
        # # Use local PET if available, otherwise use station PET
        # active_pet = pet_val if pd.notna(pet_val) else station_pet_val
        
        # if pd.notna(active_pet) and daily_et > active_pet:
        #     print(
        #         f"WARNING: Calculated ET ({daily_et:.2f} mm) > PET ({active_pet:.2f} mm) "
        #         f"for well '{current_well}' on {current_date}. Soil Layer: '{texture_code} at depth {wt_depth_cm} cm'."
        #     )

        # Append to our daily lists
        calculated_sy_list.append(layer_sy)
        calculated_et_list.append(daily_et)

    # Attach the arrays of calculated values as new columns 
    df['Sy_star'] = calculated_sy_list 
    df['ET_gw_mm'] = calculated_et_list
    df['method_id'] = METHOD_ID
    
    
    return df[
        [
            "date",
            "doy",
            "year",
            "well_id",
            "ET_gw_mm",
            "R_mm",
            "S_mm",
            "Sy_star",
            "method_id",
            "gw_00"
        ]
    ]

def estimate_ET_White_VG(daily_df: pd.DataFrame, 
                         soil_df: pd.DataFrame,
                         vg_df: pd.DataFrame,
                         year: int = 2025
) -> pd.DataFrame:
    """
    ET_g (mm/day) via White (1932) with Sy from the van Genuchten (1980)
    retention function (ROSETTA class-average parameters, Schaap et al. 2001),
    based on the single horizon at the midnight water table. VG analog of
    estimate_ET_White_Duke_Sy: Sy = theta_s - theta(column height).
    """
    check_vg_params(vg_df)
    return estimate_ET_White_profile_Sy(
        daily_df, soil_df, vg_df, VG_PARAM_NAMES,
        sy_function=sy_vg,
        method_id="White_VG", year=year)

def estimate_ET_White_VG_slice(daily_df: pd.DataFrame,
                               soil_df: pd.DataFrame,
                               vg_df: pd.DataFrame,
                               year: int = 2025,
                               fixed_sy_by_code: dict = None,
                               legacy_slices: bool = False
) -> pd.DataFrame:
    """
    ET_g (mm/day) via White (1932) with equilibrium Sy integrated over 1-cm
    slices from the water table up to the surface (or capillary break),
    each slice using the VG parameters of its own horizon (layered soils).
    No drainage-time correction. See vg_slice_table for details.
    """
    check_vg_params(vg_df)

    def sy_function(active, horizons):
        return sy_vg_slices(active, horizons, kinematic=False,
                            fixed_sy_by_code=fixed_sy_by_code,
                            legacy_slices=legacy_slices)

    return estimate_ET_White_profile_Sy(
        daily_df, soil_df, vg_df, VG_PARAM_NAMES,
        sy_function=sy_function,
        method_id="White_VG_slice", year=year)


def estimate_ET_White_VG_slice_kinematic(
        daily_df: pd.DataFrame,
        soil_df: pd.DataFrame,
        vg_df: pd.DataFrame,
        year: int = 2025,
        observation_time_days: float = 1.0,
        fixed_sy_by_code: dict = None,
        legacy_slices: bool = False
) -> pd.DataFrame:
    """
    Uses estimate_ET_White_VG_slice with a kinematic drainage-time correction
    based on Ks (delayed or truncated yield over the observation window).
    See vg_slice_table for details and caveats.
    """
    check_vg_params(vg_df)

    def sy_function(active, horizons):
        return sy_vg_slices(active, horizons, kinematic=True,
                            observation_time_days=observation_time_days,
                            fixed_sy_by_code=fixed_sy_by_code,
                            legacy_slices=legacy_slices)

    return estimate_ET_White_profile_Sy(
        daily_df, soil_df, vg_df, VG_PARAM_NAMES,
        sy_function=sy_function,
        method_id="White_VG_slice_kinematic", year=year)


def OLD_estimate_ET_White_VG(
    daily_df: pd.DataFrame, 
    soil_df: pd.DataFrame, 
    vg_df: pd.DataFrame, 
    year: int = 2025,
) -> pd.DataFrame:
    """
    Calculates daily groundwater evapotranspiration (ET_g) 
    using a modified White method.
    
    Calculates specific yield using van Genuchten (1980) equation
    with parameters from ROSETTA, but applied and integrated across 1-cm
    slides from the water table upward to the surface (or gravel/HOF layer).
    
    A kinematic drainage time correction accounts for short drainage
    timescale, i.e. delayed or truncated yield (in time) 
    """
    
    METHOD_ID = "White_VG"
    
    # Create clean copies
    soil_clean = soil_df.copy()
    df = daily_df.copy()
    df['date'] = pd.to_datetime(df['date'])
    df = df[df['date'].dt.year == year].copy()
    df = df.sort_values(by=['well_id', 'date'])

    # Get R and S for White WTF
    df = calculate_storage_recharge(df) #smooth now happens here if SMOOTH=T
    
    # if use_pet:
    #     df = add_PET_to_gw(df, pet_df, station_PET_df, year)
    
    # Create dictionary lookup for VG (1980) params from Rosetta
    vg_lookup = vg_df.set_index('soil_texture_code').to_dict(orient='index')
    
    # Store calculated values
    calculated_sy_list = []
    calculated_et_list = []      

    # Loop through each daily groundwater record
    for _, row in df.iterrows():
        current_well = row['well_id']
        
        # Skip calculations if the groundwater data is missing for the day.
        if 'gw_00' not in row or pd.isna(row['gw_00']):
            calculated_sy_list.append(np.nan)
            calculated_et_list.append(np.nan)
            continue
            
        # Convert units from mm to cm (below the ground surface)
        wt_depth_cm = row['gw_00'] / 10.0

        # ---------------------------------------------------------
        # STANDING WATER CHECK (Negative or Zero Depth)
        # ---------------------------------------------------------
        # If the water table is at or above the ground surface, 
        # bypass the soil mechanics and set ET directly to PET or NAN.
        #
        # TODO: Address two questions:
        # 1. Is it valid to assume that ET=PET when standing water?
        # Some plants may close stomata in response to flooding,
        # unclear of the extent. Some sedges have adaptations, but MH and Willow?
        # 2. If WTD is 0 at midnight, 
        #   is it fair to assume ET=PET for the whole day?        
        if wt_depth_cm <= 0.0:
                      
            daily_et, layer_sy = estimate_stand_water_et(row,
                                                         USE_PET_IF_STAND_WATER)
            
            # Append the results and skip to the next day
            calculated_sy_list.append(layer_sy)
            calculated_et_list.append(daily_et)            
            continue
        # ---------------------------------------------------------
 
        well_horizons = soil_clean[soil_clean['well_id'] == current_well].copy()
        
        # Skip if no soil profile data is available for this well.
        if well_horizons.empty:
            # Append NaNs and continue to the next day
            calculated_sy_list.append(np.nan)
            calculated_et_list.append(np.nan)
            continue

        # Find the horizon containing the water table at midnight
        # TODO: Why only consider single horizon at midnight?
        active_horizon = well_horizons[
            (well_horizons['start_depth_cm'] <= wt_depth_cm) & 
            (well_horizons['stop_depth_cm'] > wt_depth_cm)
        ]
        
        # Skip if the water table sits outside the defined soil profile depths.
        # TODO: VG Validation, add breakpoint here, ever get set to NAN?
        if active_horizon.empty:
            # Append NaNs to keep lists the same length as the DataFrame
            calculated_sy_list.append(np.nan)
            calculated_et_list.append(np.nan)
            # skip to the next day in the loop
            continue

        # Calculate a dynamically scaled Sy 
        # based on soil texture and drainage time.
        layer_sy = get_composite_sy_kinematic(wt_depth_cm, 
                                              well_horizons, 
                                              vg_lookup, 
                                              observation_time_days=1.0)
        
        # Convert the observed storage and recharge signals 
        # into physical water depth using the calculated specific yield.
        daily_et = layer_sy * (row["R_mm"] + row["S_mm"])
        
        # JN 11/26/26 Do not overwrite negative ET here, do it for all as a filter
        # Prevent ET from dropping below zero due to noise or sudden positive storage fluctuations.
        #daily_et = max(0.0, raw_daily_et)
        
        # # Cap the calculated evapotranspiration so it does not exceed the maximum atmospheric demand (PET).
        # if pd.notna(active_pet):
        #     daily_et = min(daily_et, active_pet)

        calculated_sy_list.append(layer_sy)
        calculated_et_list.append(daily_et)

    df['Sy_star'] = calculated_sy_list 
    df['ET_gw_mm'] = calculated_et_list
    df['method_id'] = METHOD_ID
    
    return df[
        [
            "date",
            "doy",
            "year",
            "well_id",
            "ET_gw_mm",
            "R_mm",
            "S_mm",
            "Sy_star",
            "method_id",
            "gw_00"
        ]
    ]

# def estimate_ET_White_VG_Smoothed(
#     daily_df: pd.DataFrame, 
#     soil_df: pd.DataFrame, 
#     vg_df: pd.DataFrame, 
#     pet_df: pd.DataFrame,
#     station_PET_df: pd.DataFrame = None,
#     year: int = 2025,
#     smoothing_window: int=SMOOTH_DAYS  
# ) -> pd.DataFrame:
#     """
#     WARNING: Probably doesn't work anymore because JN moved smoothing
#     to calculate_storage_recharge() method on 11/26/26.
    
#     Calculates daily groundwater evapotranspiration (ET_g) using a modified White method.
#     This dynamically calculates specific yield using van Genuchten parameters and a 
#     kinematic drainage time correction to account for delayed yield in heavy soils.
#     """
    
#     METHOD_ID = "White_VG_Smooth"
    
#     df = daily_df.copy()
#     df['date'] = pd.to_datetime(df['date'])
#     df = df[df['date'].dt.year == year].copy()
    
#     df = df.sort_values(by=['well_id', 'date'])
#     # JN 11/26/26 redundant, already updated/validated well_ids
#     #df = update_wells(df)
    
#     soil_clean = soil_df.copy()

#     # JN 11/26/26 Do not want to smooth midnight, smooth R
#     df['gw_00_smooth'] = df.groupby('well_id')['gw_00'].transform(
#         lambda x: x.rolling(window=smoothing_window, min_periods=1, center=False).mean()
#     )
    
#     # 2. OVERWRITE THE RAW DATA SO THE WHITE METHOD ONLY SEES THE CLEAN SIGNAL
#     df['gw_00'] = df['gw_00_smooth']

#     # 3.  CALCULATE RECHARGE
#     df = calculate_storage_recharge(df) #smooth now happens here if SMOOTH=T
#     df = get_PET(df, pet_df, station_PET_df, year)

#     vg_lookup = vg_df.set_index('soil_texture_code').to_dict(orient='index')
    
#     calculated_sy_list = []
#     calculated_et_list = []      

#     for _, row in df.iterrows():
#         current_well = row['well_id']
        
#         # Skip calculations if the smoothed groundwater data is missing for the day.
#         if 'gw_00_smooth' not in row or pd.isna(row['gw_00_smooth']):
#             calculated_sy_list.append(np.nan)
#             calculated_et_list.append(np.nan)
#             continue
            
#         wt_depth_cm = row['gw_00_smooth'] / 10.0
        
#         # Determine the most localized Potential Evapotranspiration (PET) value available.
#         pet_val = row['PET_mm_day'] if 'PET_mm_day' in row else pd.NA
#         station_pet_val = row['station_PET_mm_day'] if 'station_PET_mm_day' in row else pd.NA
#         active_pet = pet_val if pd.notna(pet_val) else station_pet_val

#         # If the water table is at or above the ground surface, bypass the soil mechanics and set ET directly to PET.
#         if wt_depth_cm <= 0.0:
#             calculated_sy_list.append(0.0)
#             calculated_et_list.append(active_pet if pd.notna(active_pet) else 0.0)
#             continue
            
#         well_horizons = soil_clean[soil_clean['well_id'] == current_well].copy()
        
#         # Skip if no soil profile data is available for this well.
#         if well_horizons.empty:
#             calculated_sy_list.append(np.nan)
#             calculated_et_list.append(np.nan)
#             continue

#         active_horizon = well_horizons[
#             (well_horizons['start_depth_cm'] <= wt_depth_cm) & 
#             (well_horizons['stop_depth_cm'] > wt_depth_cm)
#         ]
        
#         # Skip if the water table sits outside the defined soil profile depths.
#         if active_horizon.empty:
#             calculated_sy_list.append(np.nan)
#             calculated_et_list.append(np.nan)
#             continue

#         # Calculate the dynamically scaled specific yield based on soil texture and drainage time.
#         layer_sy = get_composite_sy_kinematic(wt_depth_cm, well_horizons, vg_lookup, observation_time_days=1.0)
        
#         # Convert the observed storage and recharge signals into physical water depth using the calculated specific yield.
#         # JN 11/26/26 This will likely puke now!
#         raw_daily_et = layer_sy * (row["R_mm_smooth"] + row["S_mm_smooth"])
        
#         # Prevent ET from dropping below zero due to noise or sudden positive storage fluctuations.
#         # daily_et = max(0.0, raw_daily_et)
        
#         # # Cap the calculated evapotranspiration so it does not exceed the maximum atmospheric demand (PET).
#         # if pd.notna(active_pet):
#         #     daily_et = min(daily_et, active_pet)

#         calculated_sy_list.append(layer_sy)
#         calculated_et_list.append( raw_daily_et )

#     df['Sy_star'] = calculated_sy_list 
#     df['ET_gw_mm'] = calculated_et_list
#     df['method_id'] = METHOD_ID
    
#     return df[
#         [
#             "date",
#             "doy",
#             "year",
#             "well_id",
#             "ET_gw_mm",
#             "R_mm",
#             "S_mm",
#             "Sy_star",
#             "method_id",
#             "gw_00"
#         ]
#     ]

def estimate_ET_Shaw(
    daily_df: pd.DataFrame,
    #pet_df: pd.DataFrame,
    df_well_logs: pd.DataFrame,
    df_extinction: pd.DataFrame,
    # station_PET_df: pd.DataFrame = None,
    # pet_col: str = "PET_mm_day",
    year: int = 2025,
) -> pd.DataFrame:
    """Calculates Groundwater Evapotranspiration (GWET) based on the Shaw method
    (Equation 17). This function evaluates the limiting soil layer in the
    vadose zone and calculates ET directly from Potential Evapotranspiration
    (PET). If specific well PET is missing, it falls back to station PET and
    notifies the user.
    """

    # PREPARE AND FILTER DATA USING HELPER
    merged_df, logs = prepare_merged_et_df(
        df_input=daily_df,
        #pet_df=pet_df,
        #station_PET_df=station_PET_df,
        df_well_logs=df_well_logs,
        #pet_col=pet_col,
        year=year,
    )


    def apply_shaw_equation(row):
        """Applies Equation 17 for a single day at a single well.

        GWET/PET = 1 (for d <= d'') GWET/PET = y0 + exp(-b(d - d'')) (for d >
        d'')
        """
        wtd_mm = row["gw_00"]
        well = row["well_id"]
        cover = row["cover_type"]
        date_str = row["date"].strftime("%Y-%m-%d")

        # Safely extract the fallback station PET, returning NaN if it doesn't exist
        station_PET = (
            row["PET_station_mm_day"]
            if "PET_station_mm_day" in row
            else np.nan
        )

        # Determine the active PET to use for the calculation
        if pd.notna(row["PET_well_mm_day"]):
            # Primary PET data is available
            active_pet = row["PET_well_mm_day"]
        elif pd.notna(station_PET):
            # Primary is missing, use fallback and print a notification statement
            active_pet = station_PET
            # print(
            #     f"Notice: Missing specific PET for Well {well} on {date_str}. Substituted with Station PET ({active_pet:.3f} mm)."
            # )
        else:
            # No PET data available at all to drive ET, return NaN
            return np.nan

        # If water table depth is missing, we cannot calculate GWET
        if pd.isna(wtd_mm):
            return np.nan
        try:
            # ISOLATE VADOSE ZONE: Filter soil logs to only include layers ABOVE the current water table
            vadose_zone = logs[
                (logs["well_id"] == well) & (logs["start_depth_mm"] < wtd_mm)
            ]
            # Exclude Highly Organic ('HO') layers as they usually don't dictate the capillary block
            vadose_mineral = vadose_zone[vadose_zone["soil_texture_code"] != "HO"]
        except KeyError as missing_key:
                raise ValueError(
                    f"DATA ERROR: The data is missing for  {well} on {date_str}. Please check the soil logs and ensure all required columns are present."
                )

        # Get the unique soil texture codes currently present in the vadose zone
        textures = vadose_mineral["soil_texture_code"].unique()

        # Lookup the extinction parameters (y0, b, d'') for these specific textures
        ext_params = df_extinction[
            df_extinction["Soil Texture Code"].isin(textures)
        ]

        # If no matching parameters are found in the lookup table, assume fully coupled
        if ext_params.empty:
            return active_pet

        # DYNAMIC COLUMN NAMES: Identify the correct columns based on the land cover type
        d_double_prime_col = f"{cover} d'' (mm)"
        y0_col = f"{cover} y0"           # Removed the underscore
        b_col = f"{cover} b (cm-1)"      # Added the units to match the header exactly

        # IDENTIFY LIMITING LAYER: The layer with the tightest capillary constraint (smallest d'')
        min_d_double_prime = ext_params[d_double_prime_col].min()

        # Isolate the row in the parameters table corresponding to this limiting layer
        limiting_row = ext_params[
            ext_params[d_double_prime_col] == min_d_double_prime
        ].iloc[0]

        # Extract the specific parameters needed for Equation 17
        d_double_prime_mm = limiting_row[d_double_prime_col]
        y0 = limiting_row[y0_col]
        b = limiting_row[b_col]

        # APPLY EQUATION 17
        if wtd_mm <= d_double_prime_mm:
            # Phase 1: Water table is shallower than d''. Roots have full access to water.
            # GWET / PET = 1 -> GWET = PET
            return active_pet
        else:
            # Phase 2: Water table is deeper than d''. Roots rely on decaying capillary rise.
            # Equation uses 'b' which is in units of cm^-1 (per Table 3).
            # Therefore, we MUST convert the depth difference (d - d'') from mm to cm!
            depth_diff_cm = (wtd_mm - d_double_prime_mm) / 10.0

            # Calculate the ratio: y0 + e^(-b * (d - d''))
            ratio = y0 + np.exp(-b * depth_diff_cm)

            # Mathematical safeguard: y0 can be slightly negative (e.g., -0.012).
            # At extreme depths, the exponential term approaches 0, which could make the total ratio negative.
            # ET cannot be negative, so we floor the ratio at 0.0.
            ratio = max(0.0, ratio)

            # Final GWET is the calculated ratio multiplied by the active PET
            return active_pet * ratio


    # Apply the row-by-row function across the entire dataframe to generate the new ET column
    merged_df["ET_gw_mm"] = merged_df.apply(apply_shaw_equation, axis=1)

    # Explicitly label the method used for future tracking
    merged_df["method_id"] = "Shaw_Eq17"

    # Ensure structural columns exist even if they weren't in the original daily_df
    # This prevents KeyError during the final column selection
    for col in ["R_mm", "S_mm", "Sy_star", "meadow_id", "hydrogeo_zone"]:
        if col not in merged_df.columns:
            merged_df[col] = np.nan

    # Return the final organized dataframe, dropping any rows where ET could not be calculated
    return merged_df[
        [
            "date",
            "doy",
            "year",
            "well_id",
            "meadow_id",
            "hydrogeo_zone",
            "plant_type",
            "ET_gw_mm",
            "R_mm",
            "S_mm",
            "Sy_star",
            "method_id",
            "gw_00",
        ]
    ].dropna(subset=["ET_gw_mm"])

# def calculate_GWET_shaw(
#     daily_df: pd.DataFrame,
#     pet_df: pd.DataFrame,
#     df_well_logs: pd.DataFrame,
#     df_extinction: pd.DataFrame,
#     station_PET_df: pd.DataFrame = None,
#     pet_col: str = "PET_mm_day",
#     year: int = 2025,
# ) -> pd.DataFrame:
#     """Calculates Groundwater Evapotranspiration (GWET) based on the Shah method

#     (Equation 17). This function evaluates the limiting soil layer in the
#     vadose zone and calculates ET directly from Potential Evapotranspiration
#     (PET). If specific well PET is missing, it falls back to station PET and
#     notifies the user.
#     """

#     # PREPARE AND FILTER DATA USING HELPER
#     merged_df, logs = prepare_merged_et_df(
#         df_input=daily_df,
#         pet_df=pet_df,
#         station_PET_df=station_PET_df,
#         df_well_logs=df_well_logs,
#         pet_col=pet_col,
#         year=year,
#     )


#     def apply_shaw_equation(row):
#         """Applies Equation 17 for a single day at a single well.

#         GWET/PET = 1 (for d <= d'') GWET/PET = y0 + exp(-b(d - d'')) (for d >
#         d'')
#         """
#         wtd_mm = row["gw_00"]
#         well = row["well_id"]
#         cover = row["cover_type"]
#         date_str = row["date"].strftime("%Y-%m-%d")

#         # Safely extract the fallback station PET, returning NaN if it doesn't exist
#         station_PET = (
#             row["station_PET_mm_day"]
#             if "station_PET_mm_day" in row
#             else np.nan
#         )

#         # Determine the active PET to use for the calculation
#         if pd.notna(row[pet_col]):
#             # Primary PET data is available
#             active_pet = row[pet_col]
#         elif pd.notna(station_PET):
#             # Primary is missing, use fallback and print a notification statement
#             active_pet = station_PET
#             print(
#                 f"Notice: Missing specific PET for Well {well} on {date_str}. Substituted with Station PET ({active_pet:.3f} mm)."
#             )
#         else:
#             # No PET data available at all to drive ET, return NaN
#             return np.nan

#         # If water table depth is missing, we cannot calculate GWET
#         if pd.isna(wtd_mm):
#             return np.nan
#         try:
#             # ISOLATE VADOSE ZONE: Filter soil logs to only include layers ABOVE the current water table
#             vadose_zone = logs[
#                 (logs["well_id"] == well) & (logs["start_depth_mm"] < wtd_mm)
#             ]
#             # Exclude Highly Organic ('HO') layers as they usually don't dictate the capillary block
#             vadose_mineral = vadose_zone[vadose_zone["soil_texture_code"] != "HO"]
#         except KeyError as missing_key:
#                 raise ValueError(
#                     f"DATA ERROR: The data is missing for {well} on {date_str}. Please check the soil logs and ensure all required columns are present."
#                 )

#         # Get the unique soil texture codes currently present in the vadose zone
#         textures = vadose_mineral["soil_texture_code"].unique()

#         # Lookup the extinction parameters (y0, b, d'') for these specific textures
#         ext_params = df_extinction[
#             df_extinction["Soil Texture Code"].isin(textures)
#         ]

#         # If no matching parameters are found in the lookup table, assume fully coupled
#         if ext_params.empty:
#             return active_pet

#         # DYNAMIC COLUMN NAMES: Identify the correct columns based on the land cover type
#         d_double_prime_col = f"{cover} d'' (mm)"
#         y0_col = f"{cover} y0"           # Removed the underscore
#         b_col = f"{cover} b (cm-1)"      # Added the units to match the header exactly

#         # IDENTIFY LIMITING LAYER: The layer with the tightest capillary constraint (smallest d'')
#         min_d_double_prime = ext_params[d_double_prime_col].min()

#         # Isolate the row in the parameters table corresponding to this limiting layer
#         limiting_row = ext_params[
#             ext_params[d_double_prime_col] == min_d_double_prime
#         ].iloc[0]

#         # Extract the specific parameters needed for Equation 17
#         d_double_prime_mm = limiting_row[d_double_prime_col]
#         y0 = limiting_row[y0_col]
#         b = limiting_row[b_col]

#         # APPLY EQUATION 17
#         if wtd_mm <= d_double_prime_mm:
#             # Phase 1: Water table is shallower than d''. Roots have full access to water.
#             # GWET / PET = 1 -> GWET = PET
#             return active_pet
#         else:
#             # Phase 2: Water table is deeper than d''. Roots rely on decaying capillary rise.
#             # Equation uses 'b' which is in units of cm^-1 (per Table 3).
#             # Therefore, we MUST convert the depth difference (d - d'') from mm to cm!
#             depth_diff_cm = (wtd_mm - d_double_prime_mm) / 10.0

#             # Calculate the ratio: y0 + e^(-b * (d - d''))
#             ratio = y0 + np.exp(-b * depth_diff_cm)

#             # Mathematical safeguard: y0 can be slightly negative (e.g., -0.012).
#             # At extreme depths, the exponential term approaches 0, which could make the total ratio negative.
#             # ET cannot be negative, so we floor the ratio at 0.0.
#             ratio = max(0.0, ratio)

#             # Final GWET is the calculated ratio multiplied by the active PET
#             return active_pet * ratio


#     # Apply the row-by-row function across the entire dataframe to generate the new ET column
#     merged_df["ET_gw_mm"] = merged_df.apply(apply_shaw_equation, axis=1)

#     # Explicitly label the method used for future tracking
#     merged_df["method_id"] = "Shaw_Eq17"

#     # Ensure structural columns exist even if they weren't in the original daily_df
#     # This prevents KeyError during the final column selection
#     for col in ["R_mm", "S_mm", "Sy_star", "meadow_id", "hydrogeo_zone"]:
#         if col not in merged_df.columns:
#             merged_df[col] = np.nan

#     # Return the final organized dataframe, dropping any rows where ET could not be calculated
#     return merged_df[
#         [
#             "date",
#             "doy",
#             "year",
#             "well_id",
#             "meadow_id",
#             "hydrogeo_zone",
#             "plant_type",
#             "ET_gw_mm",
#             "R_mm",
#             "S_mm",
#             "Sy_star",
#             "method_id",
#             "gw_00",
#         ]
#     ].dropna(subset=["ET_gw_mm"])


def filter_ET_by_precip(et_df: pd.DataFrame, precip_df: pd.DataFrame, threshold_mm: float = 8.0, recovery_days: int = 3) -> pd.DataFrame:
    """
    Filters out storage, recharge, and Sy terms when heavy precipitation and 
    subsequent recovery days by setting target columns to NaN.

    Parameters:
    et_df: populated ET estimate dataframe to filter
    precip_df: dataframe with columns: date, precip_mm_day
    threshold_mm: precipitation threshold to filter by in mm
    recovery_days: number of days to exclude after a heavy precipitation event
    
    Returns:
    filtered ET estimate dataframe
    """
    # ---- 1. CREATE THE MASK ----
    
    # Make a copy to protect the original data, sort chronologically so the rolling window 
    # looks backward in time correctly, and reset the index to prevent alignment errors.
    p_df = precip_df.copy().sort_values("date").reset_index(drop=True)
    
    # Create a boolean series (True/False) flagging days where rain met or exceeded the threshold.
    high_precip = p_df["precip_mm_day"] >= threshold_mm
    
    # Calculate the total window size (the rain event day itself + the number of recovery days).
    window_size = recovery_days + 1
    
    # Apply a rolling window that looks backward. If any day in that window was a 
    # "high_precip" day (True), .max() evaluates to True for the current day, 
    # effectively dragging the exclusion flag forward through the recovery period.
    p_df["exclude_ET"] = high_precip.rolling(window=window_size, min_periods=1).max().astype(bool)
    
    # ---- 2. APPLY THE MASK ----
    
    # Merge the True/False mask into the calculated ET dataframe, matching exactly by date.
    # A 'left' merge ensures we don't accidentally drop ET dates just because they are missing from weather data.
    filtered_df = et_df.merge(p_df[["date", "exclude_ET"]], on="date", how="left")
    
    # If any dates in the ET data didn't have weather data, assume it didn't rain (False).
    filtered_df["exclude_ET"] = filtered_df["exclude_ET"].fillna(False)
    
    # ----  PRINT DROPPED DAYS SUMMARY ----
    # Isolate the records that are flagged for exclusion
    dropped_records = filtered_df[filtered_df["exclude_ET"]]
    
    if not dropped_records.empty:
        print(f"\n--- Masking {len(dropped_records)} ET records to NaN due to precip >= {threshold_mm} mm + {recovery_days} recovery days ---")
        
        # Use .unique() before .tolist() to get only the unique dates
        dates = dropped_records["date"].dt.strftime("%Y-%m-%d").unique().tolist()
        
        print(f"Setting records to NaN for {len(dates)} days -> {dates} \n"
        "--------------------------------------------------------------------------------------------------\n")
    else:
        print(f"\n--- No ET records masked due to precipitation (threshold = {threshold_mm} mm) ---\n")
    
    # Set target columns to NaN for the flagged rows using .loc
    filtered_df.loc[filtered_df["exclude_ET"], ["ET_gw_mm", "R_mm", "S_mm", "Sy_star"]] = np.nan
    
    # Drop the temporary "exclude_ET" column to keep the dataframe clean.
    filtered_df = filtered_df.drop(columns=["exclude_ET"])
    
    return filtered_df

def filter_ET_by_well_depth(et_df: pd.DataFrame, gw_df: pd.DataFrame, 
                            well_df: pd.DataFrame, 
                            buffer_mm: float = 10.0) -> pd.DataFrame:
    """
    Sets storage, recharge, and Sy terms to NA for days when the gw level 
    drops below the total depth of the well, minus a safety buffer. 

    Parameters:
    et_df: populated ET estimate dataframe to filter
    gw_df: daily groundwater dataframe with start-of-day gw levels (gw_00, now in mm)
    well_df: dataframe with soil survey data including stop_depth_cm to calculate total well depth
    buffer_mm: safety buffer in mm to exclude data before the well goes completely dry (default is 10.0 mm / 1 cm)
    
    Returns:
    filtered ET estimate dataframe
    """
    # ---- 1. FIND TOTAL WELL DEPTHS (Convert cm to mm) ----
    max_depths = well_df.groupby("well_id")["stop_depth_cm"].max().reset_index()
    max_depths["total_well_depth_mm"] = max_depths["stop_depth_cm"] * 10.0
    
    # get alternative max depth for wells with mud present
    max_depth_alt = pd.read_csv(groundwater_max_filepath)
    max_depth_alt["well_max_depth_mm"] = max_depth_alt["well_max_cm"] * 10.0
    max_depths = max_depths.set_index("well_id")
    max_depth_alt = max_depth_alt.set_index("well_id")
    # replace matching rows (by well_id) in max_depths from max_depths_alt
    max_depths.update(
        max_depth_alt.rename(columns={"well_max_depth_mm": "total_well_depth_mm"})
    )

    max_depths = max_depths.reset_index()
    
    
    # ---- 2. GET DAILY GROUNDWATER LEVELS ----
    # Extract just the identifiers and the start-of-day groundwater depth (gw_00 is in mm)
    gw_levels = gw_df[["well_id", "date", "gw_00"]].copy()
    
    # ---- 3. CREATE THE EXCLUSION MASK ----
    mask_df = gw_levels.merge(max_depths[["well_id", "total_well_depth_mm"]], on="well_id", how="left")
    
    # Flag days where the water depth is deeper than the well bottom minus the buffer (all units in mm)
    mask_df["is_dry"] = mask_df["gw_00"] >= (mask_df["total_well_depth_mm"] - buffer_mm)
    
    # ---- 4. PRINT DROPPED DAYS SUMMARY ----
    dry_records = mask_df[mask_df["is_dry"]]
    if not dry_records.empty:
        print(f"\n--- Setting {len(dry_records)} records to NaN due to dry well conditions (buffer = {buffer_mm} mm) ---")
        for well, group in dry_records.groupby("well_id"):
            dates = group["date"].dt.strftime("%Y-%m-%d").tolist()
            print(f"{well}: Masked {len(dates)} days")
            #print(f"{well}: Masked {len(dates)} days -> {dates}")
        print("----------------------------------------------------------------------------------\n")
    else:
        print(f"\n--- No ET records masked due to dry well conditions (buffer = {buffer_mm} mm) ---\n") 

    # ---- 5. APPLY THE MASK TO ET DATA ----
    filtered_et = et_df.merge(mask_df[["well_id", "date", "is_dry"]], on=["well_id", "date"], how="left")
    
    # Rows with no match in the mask (no depth data) are treated as not dry.
    # Without this, NaN in a boolean mask raises an error in .loc
    filtered_et["is_dry"] = filtered_et["is_dry"].fillna(False).astype(bool)

    # Set target columns to NaN for flagged rows.
    # Sy_star is also invalid here: when the well is dry, the logger reads the
    # bottom of the well, not the water table, so Sy is computed from a false
    # depth. (Contrast with rain days, where the depth is real and Sy is
    # valid; only R and S are contaminated, so Sy is NOT masked there.)
    filtered_et.loc[filtered_et["is_dry"],
                    ["ET_gw_mm", "R_mm", "S_mm", "Sy_star"]] = np.nan
    
    # Drop the temporary column
    filtered_et = filtered_et.drop(columns=["is_dry"]) 

    return filtered_et

  
def plot_ET_bywell(
        ET_df,
        method_id,
        years=None,
        precip_df: pd.DataFrame | None = None,
        save_dir=None):
    """
    
    Plot ET in cm/day for each well as a line; one plot per well.

    Parameters
    ----------
    ET_df : pandas.DataFrame
        Daily ET estimates.
    method_id : str
        ET estimation method to plot.
    years : int or list[int], optional
        Year(s) to include (e.g., 2025).
    precip_df: optional
    save_dir : pathlib.Path or str, optional
        If provided, save one figure per well.
    """
    
    # get ET for the prescribed method
    df = ET_df[ET_df["method_id"] == method_id].copy()
    
    if years is not None:
        if isinstance(years, int):
            years = [years]
        df = df[df["year"].isin(years)]
    
    if df.empty:
        raise ValueError("No ET data after filtering by method/year.")

    # --- Loop over well_ids with groupby ---
    for well_id, well_df in df.groupby("well_id"):
        
        well_df = well_df.sort_values("date")

        fig, ax1 = plt.subplots(figsize=(8, 4))
        fig.suptitle(f"Daily ET via {method_id} for {well_id}")
        
# ---- ET line (Dominant Foreground) ----
        l1 = ax1.plot(
            well_df["date"],
            well_df["ET_gw_mm"],
            linewidth=1.5,        # Thicker line makes it dominant
            color="black",        # High contrast color
            zorder=3,             # Forces ET to be drawn on top of everything
            label="ET"
        )
        
        # Set primary axis labels
        ax1.set_ylabel("ET (mm/day)")
        ax1.set_xlabel("Date")
        
        # ---- Create Secondary Y-Axis ----
        ax2 = ax1.twinx()
# ---- Storage line (Secondary Y-Axis) ----
        l2 = ax2.plot(
            well_df["date"],
            well_df["S_mm"],
            linewidth=0.8,
            color="lightgreen",   # Lighter green
            zorder=2,             # Draws this line above Recharge
            label="Storage (S)"
        )
        
    
# ---- Recharge line  ----
        l3 = ax2.plot(
            well_df["date"],
            well_df["R_mm"],
            linewidth=0.8,
            color="lightcoral",   # Lighter red, bypasses the need for alpha
            zorder=1,             # Draws this line first (at the bottom)
            label="Recharge (R)"
        )
        """
        # ---- Optional precipitation ----
        if precip_df is not None:
            merged = well_df.merge(
                precip_df,
                on="date",
                how="left"
            )

            ax2 = ax1.twinx()
            ax2.bar(
                merged["date"],
                merged["precip_mm_day"],
                width=1.0,
                alpha=0.3
            )
            ax2.set_ylabel("Precipitation (mm)")
        """

        # Set secondary axis label
        ax2.set_ylabel("Recharge & Storage (mm/day)")

        # ---- Force Primary Axis on Top ----
        # twinx() draws ax2 on top of ax1 by default. This forces ax1 back to the top
        # and makes its background transparent so ax2 is visible underneath.
        ax1.set_zorder(ax2.get_zorder() + 1)
        ax1.patch.set_visible(False)

        # ---- Combine Legends ----
        # Because we have two axes, calling .legend() normally creates two separate boxes.
        # This combines the labels from both axes into a single legend.
        lines = l1 + l2 + l3
        labels = [l.get_label() for l in lines]
        # Move legend below the plot, centered, with items in 3 columns
        ax1.legend(lines, labels, loc="upper center", bbox_to_anchor=(0.5, -0.35), ncol=3)
        
        fig.autofmt_xdate()
        
        if save_dir is not None:
            fname = f"ET_{method_id}_{well_id}_{'_'.join(map(str, years))}_filtered.eps"
            fig.savefig(save_dir / fname, format="eps", bbox_inches="tight")
            plt.close(fig)
        else:
            plt.show()

def plot_Storage_Recharge_bar(ET_df, method_id, year, save_dir=None):
    index = ['method_id','S_mm','R_mm','year','well_id','date']
    df = ET_df[index]
    filtered_df = df[(df['year'] == year) & (df['method_id'] == method_id)]

    for well_id, well_df in filtered_df.groupby('well_id'):
        fig, ax1 = plt.subplots(figsize=(6, 6))
        well_df['clean_date'] = pd.to_datetime(well_df['date']).dt.strftime('%m-%d')
        plot_df = well_df.set_index('clean_date')[['S_mm_proportion', 'R_mm_proportion']]
        plot_df.plot(
            kind='bar',
            stacked=True, 
            color=['teal','cornflowerblue'],
            ax = ax1,
            width = 1.0)
        ax1.set(xlabel='Date', 
                ylabel='GW Levels (mm)', 
                title=f'{method_id}_{well_id}')
        ax1.legend(['Storage', 'Recharge'], bbox_to_anchor=(1.05, 1), loc='upper left')

        # 1. Grab all the current tick locations and their text labels
        ticks = ax1.get_xticks()
        labels = [item.get_text() for item in ax1.get_xticklabels()]
        
        # 2. Overwrite the axis to ONLY include every 14th tick and label
        # The [::14] tells Python to slice the list, taking every 14th item
        ax1.set_xticks(ticks[::15])
        ax1.set_xticklabels(labels[::15])

        # Optional: rotate the ones that are visible so they read perfectly flat
        ax1.tick_params(axis='x', rotation=0)
        if save_dir is not None:
            fname = f"Storage_and_Recharge_{method_id}_{well_id}_{year}_BAR.eps"
            fig.savefig(save_dir / fname, format="eps", bbox_inches="tight")
            plt.close(fig)
        else:
            plt.show()


def plot_ET_prop_bar(ET_df: pd.DataFrame, 
                     PET_well_df: pd.DataFrame, 
                     pet_station_df: pd.DataFrame, 
                     gw_df: pd.DataFrame, 
                     method_id: str, 
                     year: int, 
                     soil_df: pd.DataFrame = None,
                     weather_df: pd.DataFrame = None, 
                     save_dir=None):
    """
    Plots proportional Net ET bars and PET line on the left axis, 
    and daily average temperature (Fahrenheit) on a secondary right axis.
    Saves the figures as .eps files or displays them.
    """
    # Process ET_df and apply its unique method_id filter
    ET_df = process_date_and_year(ET_df, 'date', year)
    ET_df = ET_df[ET_df['method_id'] == method_id]

    # Filter the other dataframes to the same year for consistency
    gw_df = process_date_and_year(gw_df, 'datetime', year)
    PET_well_df = process_date_and_year(PET_well_df, 'Date', year)
    pet_station_df = process_date_and_year(pet_station_df, 'Date', year)

    # Calculate proportion storage and recharge
    ET_df['S_mm_proportion'] = ET_df['Sy_star'] * ET_df['S_mm'] 
    ET_df['R_mm_proportion'] = ET_df['Sy_star'] * ET_df['R_mm']

    # Combine dataframes using left joins on the true datetime
    filtered_df = ET_df.merge(PET_well_df, how='left', on=['well_id', 'date_dt'])
    
    if weather_df is None or weather_df.empty:
        print(f"Weather data for year {year} is empty. Temperature data will not be plotted.")
    else:
        weather_df = process_date_and_year(weather_df, 'date', year)
        filtered_df = filtered_df.merge(weather_df, how='left', on='date_dt')
    
    # Merge Station PET safely by date only 
    station_subset = pet_station_df[['date_dt', 'PET_mm_day']].rename(columns={'PET_mm_day': 'PET_station_mm_day'})
    filtered_df = filtered_df.merge(station_subset, how='left', on='date_dt')

    for well_id, well_df in filtered_df.groupby('well_id'):
        fig, (ax1, ax3) = plt.subplots(2, 1, figsize=(8, 10), sharex=True)

        well_gw = gw_df[gw_df['well_id'] == well_id].sort_values('date_dt')
        dates = well_df['date_dt'].tolist()

        ET_net = well_df['ET_gw_mm']

        if well_df[['S_mm', 'R_mm']].isna().all().all() or method_id == "Shaw_Eq17":
            ax1.bar(dates, ET_net, width=1.0, color='mediumpurple', label='Total ET')
        else:
            total_abs = well_df['S_mm_proportion'].abs() + well_df['R_mm_proportion'].abs()
            s_prop = np.where(total_abs == 0, 0, well_df['S_mm_proportion'].abs() / total_abs)
            r_prop = np.where(total_abs == 0, 0, well_df['R_mm_proportion'].abs() / total_abs)

            s_bar_heights = ET_net * s_prop
            r_bar_heights = ET_net * r_prop

            ax1.bar(dates, s_bar_heights, width=1.0, color='teal', label='Storage')
            ax1.bar(dates, r_bar_heights, bottom=s_bar_heights, width=1.0, color='cornflowerblue', label='Recharge')

        if 'PET_well_mm_day' in well_df.columns:
            pet_mm = well_df['PET_mm_day'] 
            ax1.plot(dates, pet_mm, color='crimson', linewidth=2, label='PET (mm)')

        if 'PET_station_mm_day' in well_df.columns:
            pet_station_mm = well_df['PET_station_mm_day']
            ax1.plot(dates, pet_station_mm, color='darkred', linestyle=':', linewidth=2, label='Station PET (mm)')   

        ax1.axhline(0, color='black', linewidth=0.5)
        ax1.set(ylabel='Net ET / PET (mm)')
        
        ax2 = ax1.twinx() 
        if 'temp_25ft_C' in well_df.columns:
            ax2.plot(dates, well_df['temp_25ft_C'], color='darkorange', linestyle='--', linewidth=1.25, alpha=0.5, label='Temp 25ft (°C)')
        
        ax2.set_ylabel('Air Temperature (°C)')
        
        ax1_min, ax1_max = ax1.get_ylim()
        ax2_max = 40.0
        ax2_min = ax1_min * (ax2_max / ax1_max) if ax1_max != 0 else 0
        ax2.set_ylim(ax2_min, ax2_max)

        # ---- PLOTTING GROUNDWATER (ax3) ----
        if not well_gw.empty:
            ax3.plot(well_gw['date_dt'], well_gw['ground_to_water_m'], color='navy', linewidth=1.2, label='10-Min Water Level', zorder=2)
            
            if soil_df is not None:
                well_soil = soil_df.copy()
                well_soil = well_soil[well_soil['well_id'] == well_id].copy()
                
                if not well_soil.empty:
                    # FIX: DROP DUPLICATE HORIZON ENTRIES FOR THIS WELL
                    well_soil = well_soil.drop_duplicates(
                        subset=['stop_depth_cm', 'soil_texture_code', 'gravel_amount_percent']
                    ).sort_values('stop_depth_cm')
                    
                    last_depth = -999  
                    x_pos = 0.01       
                    
                    for _, row in well_soil.iterrows():
                        depth_m = row['stop_depth_cm'] / 100.0
                        texture = str(row['soil_texture_code']) + ' ' + str(row['gravel_amount_percent'])
                        
                        if abs(depth_m - last_depth) < 0.06:
                            x_pos += 0.09 
                        else:
                            x_pos = 0.01  
                        
                        ax3.axhline(depth_m, color='red', linestyle='--', linewidth=1.0, zorder=3)
                        ax3.text(x_pos, depth_m, texture, 
                                 transform=ax3.get_yaxis_transform(), 
                                 color='red', fontsize=8, fontweight='bold', 
                                 va='bottom', ha='left', zorder=4)
                        
                        last_depth = depth_m  

            ax3.invert_yaxis()
            
        ax3.set_ylabel('Depth to Water (m)')
        ax3.set_xlabel('Date')
        ax3.grid(True, linestyle=':', alpha=0.6)
        
        auto_locator = mdates.AutoDateLocator(minticks=4, maxticks=10)
        auto_formatter = mdates.AutoDateFormatter(auto_locator)
        ax3.xaxis.set_major_locator(auto_locator)
        ax3.xaxis.set_major_formatter(auto_formatter)
        plt.setp(ax3.get_xticklabels(), rotation=0, ha='center')

        lines_1, labels_1 = ax1.get_legend_handles_labels()
        lines_2, labels_2 = ax2.get_legend_handles_labels()
        ax1.legend(lines_1 + lines_2, labels_1 + labels_2, bbox_to_anchor=(1.15, 1), loc='upper left')

        ax1.set_title(f'Daily ET {method_id} {well_id}', fontsize=12, fontweight='bold')

        plt.tight_layout()

        if save_dir is not None:
            save_path = Path(save_dir)
            fname_eps = f"ET_bar_{method_id}_{well_id}_{year}.eps"
            fig.savefig(save_path / fname_eps, format="eps", bbox_inches="tight")
            
            fname_png = f"ET_bar_{method_id}_{well_id}_{year}.png"
            fig.savefig(save_path / fname_png, format="png", bbox_inches="tight", dpi=300)
            
            plt.close(fig)
        else:
            plt.show()

def plot_ET_cat(
    ET_df: pd.DataFrame, 
    lai_df: pd.DataFrame = None, 
    pet_df: pd.DataFrame = None,
    year: int = None, 
    save_dir=None,
    end_date: str = None,
):
    """
    Creates a separate plot (figure) for each category: meadow_id, plant_type, and hydrogeo_zone.
    Within each figure, generates a vertically stacked subplot for each designation showing 
    the daily mean ET as a line. Plots PET as a dashed line and LAI.rmWAI on the secondary Y-axis.
    Places the designation name as the title of each individual subplot.
    """
    categories = {
        "meadow_id": "Meadow ID",
        "plant_type": "Plant Type",
        "hydrogeo_zone": "Hydrogeological Zone"
    }
    
    # Categorize ET data
    ET_df = well_utils.get_well_categories(ET_df)

    # Ensure datetime format for plotting
    if not pd.api.types.is_datetime64_any_dtype(ET_df["date"]):
        ET_df["date"] = pd.to_datetime(ET_df["date"])

    # --- Filter ET dataframe by year ---
    if year is not None:
        ET_df = ET_df[ET_df["date"].dt.year == year].copy()
    
    # Filter out everything after the highlighted cutoff
    if end_date is not None:
        ET_df = ET_df[ET_df["date"] <= pd.to_datetime(end_date)].copy()

    if ET_df.empty:
        print(f"No ET data available for the year {year}.")
        return
        
    valid_et_dates = ET_df["date"].unique()

    # --- Process & filter LAI dataframe ---
    lai_data = None
    if lai_df is not None:
        lai_df = lai_df.copy()
        
        # Categorize LAI data so we can filter it by designation in the loop
        lai_df = well_utils.get_well_categories(lai_df)
        
        # Strip time to get just the date
        lai_df["date_only"] = pd.to_datetime(lai_df["datetime"]).dt.normalize()
        
        if year is not None:
            lai_df = lai_df[lai_df["date_only"].dt.year == year]
            
        lai_data = lai_df

    # --- Determine Global Max LAI for uniform scaling ---
    global_max_lai = 1.0 # Default fallback
    if lai_data is not None and not lai_data.empty:
        # Get the absolute max LAI across all data for this year
        global_max_lai = lai_data['LAI.rmWAI'].max()
        # Add a 10% buffer to the top for visual breathing room
        global_max_lai = global_max_lai * 1.1 

    # --- Process & filter PET dataframe ---
    pet_data = None
    if pet_df is not None:
        pet_df = pet_df.copy()
            
        if not pd.api.types.is_datetime64_any_dtype(pet_df["Date"]):
            pet_df["Date"] = pd.to_datetime(pet_df["Date"])
            
        if year is not None:
            pet_df = pet_df[pet_df["Date"].dt.year == year]
            
        # Keep ONLY dates that exist in the ET_df to avoid empty gaps
        pet_df = pet_df[pet_df["Date"].isin(valid_et_dates)]
        pet_data = pet_df.sort_values('Date')

    # Loop through each category to create a separate figure
    for col, title in categories.items():
        
        designations = ET_df[col].dropna().unique()
        n_desig = len(designations)
        
        if n_desig == 0:
            continue
            
        # Create a figure with vertically stacked subplots, sharing BOTH X and Y axes
        fig, axes = plt.subplots(
            nrows=n_desig, 
            ncols=1, 
            figsize=(11, 2.5 * n_desig), 
            sharex=True, 
            sharey=True
        )
        
        title_suffix = f" ({year})" if year is not None else ""
        # Push the suptitle a bit higher to make room for the legend and subplot title
        fig.suptitle(f"Daily ET for {title}{title_suffix}", fontsize=15, fontweight='bold', y=1.06)
        
        if n_desig == 1:
            axes = [axes]
            
        for ax, designation in zip(axes, designations):
            
            desig_data = ET_df[ET_df[col] == designation]
            agg_data = desig_data.groupby('date')['ET_gw_mm'].agg(['mean', 'min', 'max']).reset_index()
            agg_data = agg_data.sort_values('date')
            
            if agg_data.empty:
                continue
            
            # Calculate a 4-day rolling average to smooth the ET line
            smoothed_et = agg_data['mean'].rolling(window=4, center=True, min_periods=1).mean()
            
            # 2. Plot ONLY the Smoothed Mean ET line
            ax.plot(
                agg_data['date'], 
                smoothed_et, 
                color='blue', 
                linewidth=1.5, 
                label='ET'
            )
            
            # --- SHADE NaN VALUES ---
            # Create a boolean mask looking for NaNs in the un-smoothed aggregated mean
            nan_mask = agg_data['mean'].isna()
            
            ax.fill_between(
                agg_data['date'], 
                0, 1, 
                where=nan_mask, 
                transform=ax.get_xaxis_transform(), 
                facecolor='lightgrey', 
                alpha=0.5, 
                zorder=0,
                label='Filtered / Missing'
            )
            
            # 3. Plot Station PET
            if pet_data is not None and not pet_data.empty:
                pet_col = 'PET_mm_day' if 'PET_mm_day' in pet_data.columns else pet_data.columns[-1]
                ax.plot(
                    pet_data['Date'], 
                    pet_data[pet_col], 
                    color='grey', 
                    linestyle='--', 
                    linewidth=1.5, 
                    label='Station PET'
                )
            
            ax.set_ylabel("ET & PET (mm)")
            
            # --- SET DESIGNATION AS SUBPLOT TITLE ---
            ax.set_title(f"{designation}", fontsize=12, fontweight='bold', loc='left')
            
            # 4. Secondary Y-axis (LAI.rmWAI)
            if lai_data is not None and not lai_data.empty:
                # Filter LAI data specifically for this subplot's designation FIRST
                desig_lai = lai_data[lai_data[col] == designation].copy()
                
                if not desig_lai.empty:
                    # Sort chronologically within the designation
                    desig_lai = desig_lai.sort_values('date_only')
                    
                    # AGGREGATE CAMPAIGNS BY DESIGNATION:
                    desig_lai['campaign_group'] = (desig_lai['date_only'].diff().dt.days > 3).cumsum()
                    desig_lai['plot_date'] = desig_lai.groupby('campaign_group')['date_only'].transform('min')
                    
                    # Group by our newly clustered 'plot_date' to get the mean LAI.rmWAI
                    agg_lai = desig_lai.groupby('plot_date')['LAI.rmWAI'].mean().reset_index()
                    
                    ax2 = ax.twinx()
                    
                    # DIRECT PLOT: No circles (marker removed), standard smooth connecting line
                    ax2.plot(
                        agg_lai['plot_date'], 
                        agg_lai['LAI.rmWAI'], 
                        color='tab:green', 
                        linestyle='-',
                        linewidth=1.5,
                        label='LAI'
                    )

                    ax2.set_ylabel("LAI")
                    # Force every subplot to use the exact same LAI scale
                    ax2.set_ylim(0, global_max_lai) 

        # Collect unique handles and labels from all axes (including the LAI twin axes)
        handles, labels = [], []
        for a in fig.axes:
            for handle, label in zip(*a.get_legend_handles_labels()):
                if label not in labels:
                    handles.append(handle)
                    labels.append(label)
                    
        # Place one global legend outside the subplots, just below the suptitle
        fig.legend(
            handles, 
            labels, 
            loc='upper center', 
            bbox_to_anchor=(0.5, 1.02), 
            ncol=4, # Increased to 4 to nicely fit the new "Filtered / Missing" label 
            frameon=False
        )
        
        # Format the shared bottom X-axis
        axes[-1].set_xlabel("Date")
        fig.autofmt_xdate()
        
        # Adjust vertical space to make room for subplot titles
        plt.subplots_adjust(hspace=0.25)
        
        # Save or show the category figure
        if save_dir is not None:
            save_path = Path(save_dir)
            year_str = f"_{year}" if year is not None else ""
            
            # Define the base filename WITHOUT the extension
            base_fname = f"ET_Subplots_{col}{year_str}_attempt2"
            
            # Save as PNG
            fig.savefig(save_path / f"{base_fname}.png", format="png", bbox_inches="tight", dpi=300)
            
            # Save as EPS
            fig.savefig(save_path / f"{base_fname}.eps", format="eps", bbox_inches="tight", dpi=300)
            
            plt.close(fig)
        else:
            plt.show()

def plot_gw_ET_overlay(gw_df, et_df, year):
    # See DRAFT in chatgpt here: https://chatgpt.com/s/t_6988e9118c34819181d813da8c21634b
    
    return

def plot_cumulative_et_bar(df: pd.DataFrame, save_dir: str = None, et_col: str = "ET_gw_mm", date_col: str = "date", figsize: tuple = (8, 6)):
    """
    Calculates the daily mean ET for each category (averaging across wells), 
    then sums those daily means to get the cumulative ET, plotting them as individual bar charts.
    Saves each chart separately if save_dir is provided.
    """
    # 1. Define configuration with refined, earth-tone color palettes
    meadow_palette = ["#D1C09F", "#487158"]                           # Muted tan, forest green
    hydro_palette = ["#C77464", "#5F748D", "#89AB8D"]                 # Muted brick red, slate blue, sage
    plant_palette = ["#859B6A", "#DDB73B", "#8C638A", "#A98471"]      # Olive green, mustard, muted purple, rust

    plot_config = [
        {"col": "meadow_id", "title": "Meadow", "palette": meadow_palette},
        {"col": "hydrogeo_zone", "title": "Hydrogeomorphic Zone", "palette": hydro_palette},
        {"col": "plant_type", "title": "Plant Functional Type", "palette": plant_palette}
    ]
    df = well_utils.get_well_categories(df)
    # 2. Ensure the necessary columns exist
    required_columns = [item["col"] for item in plot_config] + [et_col, date_col]
    missing_cols = [col for col in required_columns if col not in df.columns]
    
    if missing_cols:
        raise ValueError(
            f"Missing columns: {missing_cols}. "
            "Make sure the dataframe contains date and category columns."
        )

    sns.set_theme(style="whitegrid")

    # 3. Loop through configuration to create INDIVIDUAL plots
    for config in plot_config:
        col = config["col"]
        title = config["title"]
        
        # Step A: Get the mean ET for the category for each individual day
        daily_mean_df = df.groupby([date_col, col])[et_col].mean().reset_index()
        
        # Step B: Sum those daily means to get the cumulative total for the period
        cumulative_et = daily_mean_df.groupby(col)[et_col].sum().reset_index()

        # Create a new figure for EACH category
        fig, ax = plt.subplots(figsize=figsize)

        # Generate bar plot
        sns.barplot(
            data=cumulative_et, 
            x=col, 
            y=et_col, 
            ax=ax, 
            palette=config["palette"],
            hue=col,
            legend=False
        )
        
        # Place the cumulative amount at the top of each bar
        for container in ax.containers:
            ax.bar_label(container, fmt='%.1f', padding=3, fontweight='bold', color='#333333')

        # Apply formatting
        ax.set_title(f'Cumulative ET by {title}', fontsize=14, fontweight='bold', pad=15)
        ax.set_xlabel(f'{title}', fontsize=12)
        ax.set_ylabel('Cumulative Daily Mean ET (mm)', fontsize=12)
        
        # Ensure x-axis labels are horizontal (rotation=0)
        ax.tick_params(axis='x', rotation=0) 

        # Add line breaks to long plant type labels so horizontal text doesn't overlap
        if col == "plant_type":
            labels = [text.get_text().replace(' ', '\n') for text in ax.get_xticklabels()]
            ax.set_xticklabels(labels)

        # Adjust layout before saving/showing
        plt.tight_layout()

        # 4. Save or display the individual figure
        if save_dir is not None:
            save_path = Path(save_dir)
            save_path.mkdir(parents=True, exist_ok=True) # Ensure the directory exists
            
            # Define the base filename specific to the current category
            base_fname = f"ET_bar_plot_{col}"
            
            # Save as PNG
            fig.savefig(save_path / f"{base_fname}.png", format="png", bbox_inches="tight", dpi=300)
            
            # Save as EPS
            fig.savefig(save_path / f"{base_fname}.eps", format="eps", bbox_inches="tight")
            
            # Close the figure to free up memory
            plt.close(fig)
        else:
            plt.show()


def plot_cumulative_et_box(df: pd.DataFrame, well_col: str = "well_id", save_dir: str = None, et_col: str = "ET_gw_mm", figsize: tuple = (8, 6)):
    """
    Calculates the cumulative ET for each well, then creates box plots
    showing the distribution of those cumulative totals across categories.
    Saves each chart separately if save_dir is provided.
    """
    # 1. Define configuration with refined, earth-tone color palettes
    meadow_palette = ["#D1C09F", "#487158"]                           # Muted tan, forest green
    hydro_palette = ["#C77464", "#5F748D", "#89AB8D"]                 # Muted brick red, slate blue, sage
    plant_palette = ["#859B6A", "#DDB73B", "#8C638A", "#A98471"]      # Olive green, mustard, muted purple, rust

    plot_config = [
        {"col": "meadow_id", "title": "Meadow", "palette": meadow_palette},
        {"col": "hydrogeo_zone", "title": "Hydrogeomorphic Zone", "palette": hydro_palette},
        {"col": "plant_type", "title": "Plant Functional Type", "palette": plant_palette}
    ]
    df = well_utils.get_well_categories(df)
    
    # 2. Ensure the necessary columns exist
    required_columns = [item["col"] for item in plot_config] + [et_col, well_col]
    missing_cols = [col for col in required_columns if col not in df.columns]
    
    if missing_cols:
        raise ValueError(
            f"Missing columns: {missing_cols}. "
            "Make sure the dataframe contains the well identifier and category columns."
        )

    sns.set_theme(style="whitegrid")

    # 3. Loop through configuration to create INDIVIDUAL plots
    for config in plot_config:
        col = config["col"]
        title = config["title"]
        
        # Step A: Get cumulative ET for each individual well
        # We group by the category AND the well to sum the ET over the entire period
        cumulative_et_per_well = df.groupby([col, well_col])[et_col].sum().reset_index()

        # Create a new figure for EACH category
        fig, ax = plt.subplots(figsize=figsize)

        sns.boxplot(
            data=cumulative_et_per_well, 
            x=col, 
            y=et_col, 
            ax=ax, 
            palette=config["palette"],
            hue=col,
            legend=False,
            width=0.6,
            fliersize=5,
            showmeans=True, # Turns on the mean marker
            meanprops={
                "marker": "D", # Diamond shape
                "markerfacecolor": "white", 
                "markeredgecolor": "black",
                "markersize": 6
            }
        )
        
        # Apply formatting
        ax.set_title(f'Distribution of Cumulative ET by {title}', fontsize=14, fontweight='bold', pad=15)
        ax.set_xlabel(f'{title}', fontsize=12)
        ax.set_ylabel('Cumulative ET per Well (mm)', fontsize=12)
        
        # Ensure x-axis labels are horizontal (rotation=0)
        ax.tick_params(axis='x', rotation=0) 

        # Add line breaks to long plant type labels so horizontal text doesn't overlap
        if col == "plant_type":
            labels = [text.get_text().replace(' ', '\n') for text in ax.get_xticklabels()]
            ax.set_xticklabels(labels)

        # Adjust layout before saving/showing
        plt.tight_layout()

        # 4. Save or display the individual figure
        if save_dir is not None:
            save_path = Path(save_dir)
            save_path.mkdir(parents=True, exist_ok=True) # Ensure the directory exists
            
            # Define the base filename specific to the current category
            base_fname = f"ET_boxplot_{col}"
            
            # Save as PNG
            fig.savefig(save_path / f"{base_fname}.png", format="png", bbox_inches="tight", dpi=300)
            
            # Save as EPS
            fig.savefig(save_path / f"{base_fname}.eps", format="eps", bbox_inches="tight")
            
            # Close the figure to free up memory
            plt.close(fig)
        else:
            plt.show()

def plot_ET_methods_side_by_side(
    compiled_ET_df: pd.DataFrame, 
    gw_df: pd.DataFrame, 
    year: int, 
    soil_df: pd.DataFrame = None,
    save_dir=None,
    weather_df: pd.DataFrame = None,
    precip_df: pd.DataFrame = None,
    precip_threshold_mm: float = 1.0,
    recovery_days: int = 3,
    well_depth_buffer_mm: float = WELL_DEPTH_BUFFER_mm
):
    """
    Plots proportional Net ET bars for all methods stacked vertically,
    with a single shared groundwater and soil horizon plot at the very bottom.
    Includes full-height background bars for precipitation exclusion days and dry well days,
    and places legends outside the plot area.
    """
    # Filter by year and calculate proportions
    ET_df = process_date_and_year(compiled_ET_df.copy(), 'date', year)
    gw_df = process_date_and_year(gw_df, 'datetime', year)
    
    # JN 12/15/26 PET now in ET_df
    #PET_well_df = process_date_and_year(PET_well_df, 'Date', year)
    #pet_station_df = process_date_and_year(pet_station_df, 'Date', year)
    
    if weather_df is not None and not weather_df.empty:
        weather_df = process_date_and_year(weather_df, 'date', year)

    ET_df['S_mm_proportion'] = ET_df['Sy_star'] * ET_df['S_mm'] 
    ET_df['R_mm_proportion'] = ET_df['Sy_star'] * ET_df['R_mm']

    # Merge external variables
    #ET_df = ET_df.merge(PET_well_df, how='left', on=['well_id', 'date_dt'])
    
    if weather_df is not None and not weather_df.empty:
        ET_df = ET_df.merge(weather_df, how='left', on='date_dt')
        
    # station_subset = pet_station_df[['date_dt', 'PET_mm_day']].rename(columns={'PET_mm_day': 'station_PET_mm_day'})
    # ET_df = ET_df.merge(station_subset, how='left', on='date_dt')

    # ---- PREPARE PRECIPITATION EXCLUSION MASK ----
    precip_excluded_dates = set()
    if precip_df is not None and not precip_df.empty:
        p_df = precip_df.copy()
        p_df['date_dt'] = pd.to_datetime(p_df['date'])
        p_df = p_df[p_df['date_dt'].dt.year == year].sort_values('date_dt').reset_index(drop=True)
        high_precip = p_df['precip_mm_day'] >= precip_threshold_mm
        window_size = recovery_days + 1
        p_df['exclude_ET'] = high_precip.rolling(window=window_size, min_periods=1).max().astype(bool)
        precip_excluded_dates = set(p_df.loc[p_df['exclude_ET'], 'date_dt'])

    # ---- PREPARE MAX WELL DEPTHS FOR DRY WELL MASK ----
    max_depths_dict = {}
    if soil_df is not None and not soil_df.empty:
        max_depths = soil_df.groupby("well_id")["stop_depth_cm"].max().reset_index()
        max_depths["total_well_depth_mm"] = max_depths["stop_depth_cm"] * 10.0
        
        if groundwater_max_filepath.exists():
            max_depth_alt = pd.read_csv(groundwater_max_filepath)
            max_depth_alt["well_max_depth_mm"] = max_depth_alt["well_max_cm"] * 10.0
            max_depths = max_depths.set_index("well_id")
            max_depth_alt = max_depth_alt.set_index("well_id")
            max_depths.update(
                max_depth_alt.rename(columns={"well_max_depth_mm": "total_well_depth_mm"})
            )
            max_depths = max_depths.reset_index()
            
        max_depths_dict = max_depths.set_index("well_id")["total_well_depth_mm"].to_dict()

    methods = ET_df['method_id'].dropna().unique()
    num_methods = len(methods)
    total_rows = num_methods + 1  # N ET panels on top + 1 shared GW/Soil panel at bottom

    # Generate a figure for each well
    for well_id, well_df in ET_df.groupby('well_id'):
        well_gw = gw_df[gw_df['well_id'] == well_id].sort_values('date_dt')
        
        # Determine dry well dates for this well using midnight gw_00
        dry_dates = set()
        if well_id in max_depths_dict and 'gw_00' in well_df.columns:
            dry_threshold_mm = max_depths_dict[well_id] - well_depth_buffer_mm
            dry_rows = well_df[well_df['gw_00'] >= dry_threshold_mm]
            dry_dates = set(dry_rows['date_dt'])

        # Stack vertically with compact height to prevent oversized image buffers
        fig, axes = plt.subplots(
            total_rows, 1, 
            figsize=(11, 2.2 * total_rows), 
            sharex=True
        )
        
        if total_rows == 1:
            axes = [axes]
            
        # ---- Shared Sy axis range for this well ----
        # JN Add on 12/30/26: Use the same Sy scale on every method panel 
        #                     so they can be compared
        sy_max = well_df['Sy_star'].max(skipna=True)
        sy_ylim = (0.0, 1.1 * sy_max) if pd.notna(sy_max) and sy_max > 0 else (0.0, 1.0)
        sy_axes = []   # twin axes, collected for the shared legend
        
        fig.suptitle(f'ET_gw Method Comparison - {well_id} ({year})', fontsize=14, fontweight='bold', y=0.98)

        # ---- TOP N ROWS: ET METHODS ----
        for i, method_id in enumerate(methods):
            ax = axes[i]
            method_df = well_df[well_df['method_id'] == method_id].sort_values('date_dt')
            dates = method_df['date_dt'].tolist()
            ET_net = method_df['ET_gw_mm']

            # 1. Plot Full-Height Indicators (Precip Exclusion & Dry Well) behind bars
            all_dates = sorted(set(dates) | precip_excluded_dates | dry_dates)
            if dates:
                min_d, max_d = min(dates), max(dates)
                all_dates = [d for d in all_dates if min_d <= d <= max_d]

            precip_labeled = False
            dry_labeled = False
            for d in all_dates:
                d_start = d - pd.Timedelta(hours=12)
                d_end = d + pd.Timedelta(hours=12)
                
                if d in dry_dates:
                    ax.axvspan(
                        d_start, d_end, color='mistyrose', alpha=0.35, zorder=0,
                        label='Dry Well (Masked)' if not dry_labeled else ""
                    )
                    dry_labeled = True
                elif d in precip_excluded_dates:
                    ax.axvspan(
                        d_start, d_end, color='lightsteelblue', alpha=0.25, zorder=0,
                        label='Precip / Recovery (Masked)' if not precip_labeled else ""
                    )
                    precip_labeled = True

            # 2. Plot ET Bars
            if method_df[['S_mm', 'R_mm']].isna().all().all() or method_id == "Shaw_Eq17":
                ax.bar(dates, ET_net, width=0.85, color='mediumpurple', label='Total ET', zorder=2)
            else:
                total_abs = method_df['S_mm_proportion'].abs() + method_df['R_mm_proportion'].abs()
                s_prop = np.where(total_abs == 0, 0, method_df['S_mm_proportion'].abs() / total_abs)
                r_prop = np.where(total_abs == 0, 0, method_df['R_mm_proportion'].abs() / total_abs)

                s_bar_heights = ET_net * s_prop
                r_bar_heights = ET_net * r_prop

                ax.bar(dates, s_bar_heights, width=0.85, color='#009ACD', alpha=0.85, label='Storage', zorder=2)
                ax.bar(dates, r_bar_heights, bottom=s_bar_heights, width=0.85, color='deepskyblue', alpha=0.85, label='Recharge', zorder=2)

            # 3. Plot PET Lines
            if 'PET_well_mm_day' in method_df.columns:
                ax.plot(dates, method_df['PET_well_mm_day'], color='crimson', linewidth=1.8, label='PET at well (mm)', zorder=3)

            if 'PET_station_mm_day' in method_df.columns:
                ax.plot(dates, method_df['PET_station_mm_day'], color='darkred', linestyle=':', linewidth=1.8, label='PET at field station (mm)', zorder=3)   

            ax.axhline(0, color='black', linewidth=0.6, zorder=1)
            ax.set_title(method_id, fontsize=11, fontweight='bold', loc='left')
            ax.set_ylabel('ET_gw (mm)')
            ax.grid(True, axis='y', linestyle=':', alpha=0.5)
            
            # 4. Plot Sy on a secondary (right) y-axis
            # JN added on 12/30/26
            # Skip methods with no Sy (e.g. Shaw_Eq17, which uses PET directly)
            if method_df['Sy_star'].notna().any():
                ax_sy = ax.twinx()

                # One value per day; reindex to every calendar day so the line
                # breaks at missing days instead of connecting across gaps
                sy_daily = method_df.groupby('date_dt')['Sy_star'].mean()
                full_days = pd.date_range(sy_daily.index.min(),
                                          sy_daily.index.max(), freq='D')
                sy_daily = sy_daily.reindex(full_days)

                ax_sy.plot(sy_daily.index, sy_daily.values,
                           color='#0047ab', linewidth=1.2,
                           marker='.', markersize=3,
                           label='Sy (right axis)', zorder=4)
                ax_sy.set_ylim(*sy_ylim)
                ax_sy.set_ylabel('Sy (-)', color='#0047ab')
                ax_sy.tick_params(axis='y', colors='#0047ab')
                sy_axes.append(ax_sy)

        # Collect unique legend handles across all ET panels 
        # and place off-plot on the top right
        et_handles, et_labels = [], []
        
        # JN 12/30/26 changed to add Sy axes legend
        # for i in range(num_methods):
        #     for h, l in zip(*axes[i].get_legend_handles_labels()):
        #         if l and l not in et_labels:
        #             et_handles.append(h)
        #             et_labels.append(l)
        # axes[0].legend(
        #     et_handles, et_labels,
        #     loc='upper left', bbox_to_anchor=(1.01, 1.0),
        #     frameon=True, fontsize=8.5
        # )
        
        # Add Sy twin axes, and place off-plot on the top right
        for a in list(axes[:num_methods]) + sy_axes:
            for h, l in zip(*a.get_legend_handles_labels()):
                if l and l not in et_labels:
                    et_handles.append(h)
                    et_labels.append(l)
        axes[0].legend(
            et_handles, et_labels,
            loc='upper left', bbox_to_anchor=(1.08, 1.0),   # was 1.01: clear the Sy axis
            frameon=True, fontsize=8.5
        )
        
        # ---- BOTTOM ROW: SHARED GROUNDWATER & SOIL HORIZONS ----
        ax_gw = axes[-1]
        if not well_gw.empty:
            ax_gw.plot(well_gw['date_dt'], well_gw['ground_to_water_m'], color='navy', linewidth=1.2, label='10-Min Water Level', zorder=2)
            
            if soil_df is not None:
                well_soil = soil_df[soil_df['well_id'] == well_id].copy()
                
                if not well_soil.empty:
                    well_soil = well_soil.drop_duplicates(
                        subset=['stop_depth_cm', 'soil_texture_code', 'gravel_amount_percent']
                    ).sort_values('stop_depth_cm')
                    
                    last_depth = -999  
                    x_pos = 0.01       
                    horizon_labeled = False
                    
                    for _, row in well_soil.iterrows():
                        depth_m = row['stop_depth_cm'] / 100.0
                        texture = f"{row['soil_texture_code']} {row['gravel_amount_percent']}"
                        
                        if abs(depth_m - last_depth) < 0.06:
                            x_pos += 0.09 
                        else:
                            x_pos = 0.01  
                        
                        ax_gw.axhline(
                            depth_m, color='darkred', linestyle='--', linewidth=0.7, zorder=3,
                            label='Soil Horizon Boundary' if not horizon_labeled else ""
                        )
                        horizon_labeled = True
                        
                        ax_gw.text(x_pos, depth_m, texture, 
                                   transform=ax_gw.get_yaxis_transform(), 
                                   color='darkred', fontsize=8, fontweight='bold', 
                                   va='bottom', ha='left', zorder=4)
                        last_depth = depth_m  

            # Also plot max well depth / dry threshold line if available
            if well_id in max_depths_dict:
                dry_m = (max_depths_dict[well_id] - well_depth_buffer_mm) / 1000.0
                ax_gw.axhline(dry_m, color='orange', linestyle='-.', linewidth=1.2, zorder=3, label='Dry Well Threshold')

        if not ax_gw.yaxis_inverted():
            ax_gw.invert_yaxis()
            
        ax_gw.set_title('Groundwater Depth & Soil Profile', fontsize=11, fontweight='bold', loc='left')
        ax_gw.set_ylabel('Depth to Water (m)')
        ax_gw.set_xlabel('Date')
        ax_gw.grid(True, linestyle=':', alpha=0.6)
        
        auto_locator = mdates.AutoDateLocator(minticks=5, maxticks=12)
        ax_gw.xaxis.set_major_locator(auto_locator)
        ax_gw.xaxis.set_major_formatter(mdates.AutoDateFormatter(auto_locator))
        plt.setp(ax_gw.get_xticklabels(), rotation=30, ha='right')

        # Place groundwater legend completely off the plot to the right
        ax_gw.legend(
            loc='upper left', bbox_to_anchor=(1.08, 1.0),
            frameon=True, fontsize=8.5
        )

        # Reserve right margin for off-plot legends and avoid bbox_inches='tight' canvas bloat
        fig.subplots_adjust(left=0.07, right=0.74, top=0.93, bottom=0.08, hspace=0.28)

        if save_dir is not None:
            save_path = Path(save_dir)
            save_path.mkdir(parents=True, exist_ok=True)
            clean_well_id = str(well_id).strip().replace("/", "_").replace("\\", "_")
            fname = f"ET_comparison_{clean_well_id}_{year}.png"
            fig.savefig(str(save_path / fname), format="png", dpi=150)
            plt.close(fig)
        else:
            plt.show()

def plot_K_methods_side_by_side(
    compiled_ET_df: pd.DataFrame,
    gw_df: pd.DataFrame,
    year: int,
    soil_df: pd.DataFrame = None,
    save_dir=None,
    precip_df: pd.DataFrame = None,
    precip_threshold_mm: float = 1.0,
    recovery_days: int = 3,
    well_depth_buffer_mm: float = WELL_DEPTH_BUFFER_mm
):
    """
    Plots daily K (ET / PET) as a line graph for all methods stacked vertically,
    leaving gaps blank where K is NaN or 0, with a single shared groundwater and 
    soil horizon plot at the very bottom.
    Includes full-height background bars for precipitation exclusion days and dry well days,
    and places legends outside the plot area.
    """
    # Filter by year
    ET_df = process_date_and_year(compiled_ET_df.copy(), 'date', year)
    gw_df = process_date_and_year(gw_df, 'datetime', year)
    # JN 12/15/26 PET now in ET_df
    # PET_well_df = process_date_and_year(PET_well_df, 'Date', year)
    # pet_station_df = process_date_and_year(pet_station_df, 'Date', year)

    # Merge well-specific PET and station PET (if not already in ET_df)
    # if 'PET_mm_day' not in ET_df.columns:
    #     ET_df = ET_df.merge(
    #         PET_well_df[['well_id', 'date_dt', 'PET_mm_day']],
    #         how='left',
    #         on=['well_id', 'date_dt']
    #     )

    # station_subset = pet_station_df[['date_dt', 'PET_mm_day']].rename(
    #     columns={'PET_mm_day': 'PET_station_mm_day'}
    # )
    # ET_df = ET_df.merge(station_subset, how='left', on='date_dt')

    # Use well PET where available, otherwise fall back to station PET
    ET_df['active_PET'] = ET_df['PET_well_mm_day'].fillna(ET_df['PET_station_mm_day'])

    # Calculate K = ET / PET (avoid division by zero)
    ET_df['K'] = np.where(
        ET_df['active_PET'] > 0,
        ET_df['ET_gw_mm'] / ET_df['active_PET'],
        np.nan
    )

    # ---- PREPARE PRECIPITATION EXCLUSION MASK ----
    precip_excluded_dates = set()
    if precip_df is not None and not precip_df.empty:
        p_df = precip_df.copy()
        p_df['date_dt'] = pd.to_datetime(p_df['date'])
        p_df = p_df[p_df['date_dt'].dt.year == year].sort_values('date_dt').reset_index(drop=True)
        high_precip = p_df['precip_mm_day'] >= precip_threshold_mm
        window_size = recovery_days + 1
        p_df['exclude_ET'] = high_precip.rolling(window=window_size, min_periods=1).max().astype(bool)
        precip_excluded_dates = set(p_df.loc[p_df['exclude_ET'], 'date_dt'])

    # ---- PREPARE MAX WELL DEPTHS FOR DRY WELL MASK ----
    max_depths_dict = {}
    if soil_df is not None and not soil_df.empty:
        max_depths = soil_df.groupby("well_id")["stop_depth_cm"].max().reset_index()
        max_depths["total_well_depth_mm"] = max_depths["stop_depth_cm"] * 10.0

        if groundwater_max_filepath.exists():
            max_depth_alt = pd.read_csv(groundwater_max_filepath)
            max_depth_alt["well_max_depth_mm"] = max_depth_alt["well_max_cm"] * 10.0
            max_depths = max_depths.set_index("well_id")
            max_depth_alt = max_depth_alt.set_index("well_id")
            max_depths.update(
                max_depth_alt.rename(columns={"well_max_depth_mm": "total_well_depth_mm"})
            )
            max_depths = max_depths.reset_index()

        max_depths_dict = max_depths.set_index("well_id")["total_well_depth_mm"].to_dict()

    methods = ET_df['method_id'].dropna().unique()
    num_methods = len(methods)
    total_rows = num_methods + 1  # N K-panels on top + 1 shared GW/Soil panel at bottom

    for well_id, well_df in ET_df.groupby('well_id'):
        well_gw = gw_df[gw_df['well_id'] == well_id].sort_values('date_dt')

        # Determine dry well dates for this well using midnight gw_00
        dry_dates = set()
        if well_id in max_depths_dict and 'gw_00' in well_df.columns:
            dry_threshold_mm = max_depths_dict[well_id] - well_depth_buffer_mm
            dry_rows = well_df[well_df['gw_00'] >= dry_threshold_mm]
            dry_dates = set(dry_rows['date_dt'])

        # Stack vertically with compact height to prevent oversized image buffers
        fig, axes = plt.subplots(
            total_rows, 1,
            figsize=(11, 2.2 * total_rows),
            sharex=True
        )

        if total_rows == 1:
            axes = [axes]

        fig.suptitle(f'K = ET / PET for {well_id} ({year})', fontsize=14, fontweight='bold', y=0.98)

        # ---- TOP N ROWS: K = ET / PET ----
        for i, method_id in enumerate(methods):
            ax = axes[i]
            method_df = well_df[well_df['method_id'] == method_id].sort_values('date_dt')
            dates = method_df['date_dt'].tolist()

            # 1. Plot Full-Height Indicators (Precip Exclusion & Dry Well) behind data
            all_dates = sorted(set(dates) | precip_excluded_dates | dry_dates)
            if dates:
                min_d, max_d = min(dates), max(dates)
                all_dates = [d for d in all_dates if min_d <= d <= max_d]

            precip_labeled = False
            dry_labeled = False
            for d in all_dates:
                d_start = d - pd.Timedelta(hours=12)
                d_end = d + pd.Timedelta(hours=12)

                if d in dry_dates:
                    ax.axvspan(
                        d_start, d_end, color='mistyrose', alpha=0.85, zorder=0,
                        label='Dry Well (Masked)' if not dry_labeled else ""
                    )
                    dry_labeled = True
                elif d in precip_excluded_dates:
                    ax.axvspan(
                        d_start, d_end, color='deepskyblue', alpha=0.35, zorder=0,
                        label='Precip / Recovery (Masked)' if not precip_labeled else ""
                    )
                    precip_labeled = True
            # 2. Plot K = ET / PET (Line Graph with blanks for 0 and NaN)
            full_dates = pd.date_range(method_df['date_dt'].min(), method_df['date_dt'].max(), freq='D')
            method_daily = method_df.set_index('date_dt').reindex(full_dates)
            k_series = method_daily['K'].replace(0, np.nan)

            ax.plot(
                method_daily.index,
                k_series,
                color='steelblue',
                linestyle='-',
                linewidth=1.5,
                marker='o',
                markersize=2.5,
                label='K (ET / PET)',
                zorder=3
            )

            ax.axhline(1.0, color='crimson', linestyle='--', linewidth=1.2, label='K = 1.0 (ET = PET)', zorder=2)
            ax.axhline(0.0, color='black', linewidth=0.6, zorder=1)
            ax.set_title(method_id, fontsize=11, fontweight='bold', loc='left')
            ax.set_ylabel('K (ET / PET)')
            ax.grid(True, axis='y', linestyle=':', alpha=0.5)

        # Collect unique legend handles across all K panels and place off-plot on the top right
        k_handles, k_labels = [], []
        for i in range(num_methods):
            for h, l in zip(*axes[i].get_legend_handles_labels()):
                if l and l not in k_labels:
                    k_handles.append(h)
                    k_labels.append(l)
        axes[0].legend(
            k_handles, k_labels,
            loc='upper left', bbox_to_anchor=(1.01, 1.0),
            frameon=True, fontsize=8.5
        )

        # ---- BOTTOM ROW: SHARED GROUNDWATER & SOIL HORIZONS ----
        ax_gw = axes[-1]
        if not well_gw.empty:
            ax_gw.plot(well_gw['date_dt'], well_gw['ground_to_water_m'], color='navy', linewidth=1.2, label='10-Min Water Level', zorder=2)

            if soil_df is not None:
                well_soil = soil_df[soil_df['well_id'] == well_id].copy()
                if not well_soil.empty:
                    well_soil = well_soil.drop_duplicates(
                        subset=['stop_depth_cm', 'soil_texture_code', 'gravel_amount_percent']
                    ).sort_values('stop_depth_cm')

                    last_depth = -999
                    x_pos = 0.01
                    horizon_labeled = False

                    for _, row in well_soil.iterrows():
                        depth_m = row['stop_depth_cm'] / 100.0
                        texture = f"{row['soil_texture_code']} {row['gravel_amount_percent']}"

                        if abs(depth_m - last_depth) < 0.06:
                            x_pos += 0.09
                        else:
                            x_pos = 0.01

                        ax_gw.axhline(
                            depth_m, color='red', linestyle='--', linewidth=0.8, zorder=3,
                            label='Soil Horizon Boundary' if not horizon_labeled else ""
                        )
                        horizon_labeled = True

                        ax_gw.text(x_pos, depth_m, texture,
                                   transform=ax_gw.get_yaxis_transform(),
                                   color='red', fontsize=8, fontweight='bold',
                                   va='bottom', ha='left', zorder=4)
                        last_depth = depth_m

            # Also plot dry well threshold line if available
            if well_id in max_depths_dict:
                dry_m = (max_depths_dict[well_id] - well_depth_buffer_mm) / 1000.0
                ax_gw.axhline(dry_m, color='darkorange', linestyle='-.', linewidth=1.1, zorder=3, label='Dry Well Threshold')

        if not ax_gw.yaxis_inverted():
            ax_gw.invert_yaxis()

        ax_gw.set_title('Groundwater Depth & Soil Profile', fontsize=11, fontweight='bold', loc='left')
        ax_gw.set_ylabel('Depth to Water (m)')
        ax_gw.set_xlabel('Date')
        ax_gw.grid(True, linestyle=':', alpha=0.6)

        auto_locator = mdates.AutoDateLocator(minticks=5, maxticks=12)
        ax_gw.xaxis.set_major_locator(auto_locator)
        ax_gw.xaxis.set_major_formatter(mdates.AutoDateFormatter(auto_locator))
        plt.setp(ax_gw.get_xticklabels(), rotation=30, ha='right')

        # Place groundwater legend completely off the plot to the right
        ax_gw.legend(
            loc='upper left', bbox_to_anchor=(1.01, 1.0),
            frameon=True, fontsize=8.5
        )

        # Reserve right margin for off-plot legends and avoid bbox_inches='tight' canvas bloat
        fig.subplots_adjust(left=0.07, right=0.78, top=0.93, bottom=0.08, hspace=0.28)

        if save_dir is not None:
            save_path = Path(save_dir)
            save_path.mkdir(parents=True, exist_ok=True)
            clean_well_id = str(well_id).strip().replace("/", "_").replace("\\", "_")
            fname = f"K_SideBySide_{clean_well_id}_{year}.png"
            fig.savefig(str(save_path / fname), format="png", dpi=150)
            plt.close(fig)
        else:
            plt.show()

def main():
    """
    Calculates all ET methods, compiles them, saves the results, 
    and generates a side-by-side proportional bar chart for all methods.
    """
    # -- 1. I/O & DATA LOADING --
    subdaily_gw_df = pd.read_csv(groundwater_subdaily_filepath, parse_dates=["DateTime"]).rename(columns={"DateTime": "datetime"})   
    
    precip_df = load_precip_for_years(weather_subdaily_filepath, 2025)
    daily_precip_df = daily_cumulative_precip(precip_df)
    
    PET_well_df = pd.read_csv(pet_well_data_filepath)
    PET_station_df = pd.read_csv(pet_station_data_filepath)
    
    duke_df = pd.read_csv(duke_lookup_filepath)
    van_genuchten_df = pd.read_csv(vangen_lookup_filepath)
    df_extinction = pd.read_csv(extinction_data_filepath)
        
    df_soil_sy = pd.read_csv(sy_data_filepath)
    df_soil_log = pd.read_csv(soil_data_filepath)    
    
    # -- 2. PRE-PROCESSING --
    daily_gw_df = get_daily_gw_levels(subdaily_gw_df)
    print("Groundwater daily levels pre-processed.")

    # Add PET once for all methods
    daily_gw_df = add_PET_to_gw(
        daily_gw=daily_gw_df,
        well_pet=PET_well_df,
        station_pet=PET_station_df,
        pet_col=PET_COL,
    )

    # -- 3. CALCULATE ET VIA ALL METHODS --
    print("Calculating ET via White (Constant Sy)...")
    et_const = estimate_ET_White_constant_Sy(daily_gw_df)
    # TODO: Why return ET for 25 well_ids vs et_wavg has 24 vs Duke only 17?
    
    print("Calculating ET via White (Weighted Avg Sy)...")
    calculated_sy_df = average_sy(df_soil_sy, df_soil_log)
    et_wavg = estimate_ET_White_wavg_Sy(daily_gw_df, calculated_sy_df)
    
    print("Calculating ET via White (Duke Sy)...")
    et_duke = estimate_ET_White_Duke_Sy(daily_gw_df, df_soil_log, duke_df, 2025)
    
    print("Calculating ET via White (Van Genuchten)...")
    #et_vg = estimate_ET_White_VG_Smoothed(daily_gw_df, df_soil_log, van_genuchten_df, PET_df, pet_station_df, 2025)
    #et_vg = estimate_ET_White_VG(daily_gw_df, df_soil_log, van_genuchten_df, 2025)
    et_vg = estimate_ET_White_VG(daily_gw_df,
                                 df_soil_log,
                                 van_genuchten_df,
                                 year=2025)
    
    et_vg_slice = estimate_ET_White_VG_slice(daily_gw_df,
                                             df_soil_log,
                                             van_genuchten_df,
                                             #FIXED_SY_CODES,
                                             year=2025)
    
    # No difference with and without kinematic, probably because drain too slow.
    # et_vg_kin = estimate_ET_White_VG_slice_kinematic(daily_gw_df,
    #                                                  df_soil_log,
    #                                                  van_genuchten_df,
    #                                                  year=2025)

    print("Calculating ET via Shaw (Eq 17)...")
    et_shaw = estimate_ET_Shaw(daily_gw_df, df_soil_log, df_extinction, year=2025)
    
    # -- 4. COMPILE ET RESULTS --
    print("Compiling all ET results...")
    compiled_ET_df = pd.concat([et_const, et_wavg, et_duke, 
                                et_vg, et_vg_slice,
                                et_shaw], ignore_index=True)
    
    # -- 5. FILTER ET ESTIMATES --
    ET_no_rain = filter_ET_by_precip(
        compiled_ET_df, daily_precip_df, threshold_mm=1.0, recovery_days=3
    )

    final_ET_df = filter_ET_by_well_depth(
        ET_no_rain, daily_gw_df, df_soil_log, buffer_mm=WELL_DEPTH_BUFFER_mm)
    
    
    # Add PET back into final dataframe
    pet_for_results = daily_gw_df[
        ["date", "well_id", "PET_well_mm_day", "PET_station_mm_day", 
         "PET_method"]].copy()
    
    final_ET_df = final_ET_df.merge(
        pet_for_results,
        on=["date", "well_id"],
        how="left",
        validate="many_to_one",
    )
    
    print(f"Final Data Date Range: {final_ET_df['date'].min()} to {final_ET_df['date'].max()}")

    # -- SAVE COMPILED ET CALCS TO CSV --
    target_columns = ['well_id', 'date', 'doy', 'year', 'method_id', 
                      'ET_gw_mm', 'R_mm', 'S_mm', 'Sy_star',
                      "PET_well_mm_day", "PET_station_mm_day", "PET_method"]
    existing_cols = [c for c in target_columns if c in final_ET_df.columns]
    
    csv_out_path = et_data_dir / 'Compiled_ET_estimates.csv'
    final_ET_df[existing_cols].to_csv(csv_out_path, index=False)
    print(f"Saved compiled ET results to: {csv_out_path}")

    # -- PLOT SIDE-BY-SIDE METHOD COMPARISON --
    print("Generating ET side-by-side proportional bar plots...")
    plot_dir = save_plots_dir / "Method_Comparisons"
    
    plot_ET_methods_side_by_side(
            compiled_ET_df=final_ET_df,  
            gw_df=subdaily_gw_df, 
            year=2025, 
            soil_df=df_soil_log,
            save_dir=plot_dir,
            precip_df=daily_precip_df,
            precip_threshold_mm=1.0,
            recovery_days=3,
            well_depth_buffer_mm=WELL_DEPTH_BUFFER_mm
        )
        
    plot_K_methods_side_by_side(
            compiled_ET_df=final_ET_df,
            gw_df=subdaily_gw_df,
            year=2025,
            soil_df=df_soil_log,
            save_dir=plot_dir,
            precip_df=daily_precip_df,
            precip_threshold_mm=1.0,
            recovery_days=3,
            well_depth_buffer_mm=WELL_DEPTH_BUFFER_mm
        )
    
    # -- REPORT ET and Sy Stats for each method --
    print("\nET and Sy statistics by method")
    if final_ET_df.empty:
        print("No results available after filtering.")
    else:
        stats_df = final_ET_df.copy()
    
        # Handle methods without Sy estimates, or non-numeric values.
        for col in ["ET_gw_mm", "Sy_star"]:
            if col not in stats_df.columns:
                stats_df[col] = float("nan")
    
            stats_df[col] = pd.to_numeric(stats_df[col], errors="coerce")
    
            # Exclude infinite values from descriptive statistics.
            stats_df[col] = stats_df[col].replace(
                [float("inf"), float("-inf")], float("nan")
            )
    
        for method, group in stats_df.groupby("method_id", dropna=False):
            print(f"\n--- {method} ---")
            print(
                f"Rows: {len(group):,} | "
                f"Wells: {group['well_id'].nunique():,} | "
                f"Dates: {group['date'].nunique():,}"
            )
            print(
                f"Missing/invalid ET: {group['ET_gw_mm'].isna().sum():,} | "
                f"Missing/invalid Sy: {group['Sy_star'].isna().sum():,}"
            )
    
            stats = group[["ET_gw_mm", "Sy_star"]].describe().T
            print(stats.to_string(float_format=lambda x: f"{x:.3f}"))
    
    print("\nCOMPLETE!!")

if __name__ == "__main__":
    main()