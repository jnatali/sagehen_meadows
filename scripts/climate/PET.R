##########  PET CALCULATION SCRIPT  ##########  
# Author: Jennifer Natali, jennifer.natali@berkeley.edu and Wendy Feng
# Date Created: 10 December 2026
# 
# This script calculates PET via Priestley-Taylor and Penman-Monteith;
# climatic data is from either:
# - Sagehen Weather Station for all variables
# - Each well for air temperature and relative humidity
# 
# This code is under development and follows a procedural programming paradigm.
# 
# Requires  data files:
# - data/field_observations/hygrochron/hygrochron_2025_10min_per_well.csv
# - data/station_instrumentation/climate/Weather_2010_2025_10min_SagehenTower1.csv
#
# Outputs data files:
# - data/et/pet_wells_2025.csv, contains both PET_PT_mm_day and PET_PM_mm_day
# - data/et/pet_station.csv, contains both PET_PT_mm_day and PET_PM_mm_day
# 
# TODOs documented in github repo issue tracking.

# ------ IMPORTS ------

# Load libraries
# install.packages("Evapotranspiration")
library(tidyverse)
library(lubridate)
library(readr)
library(Evapotranspiration)
library(dplyr)
library(here)

# ------ INITIALIZE GLOBAL VARIABLES ------

# Input Filenames
hygrochron_file = here("data", "field_observations", "hygrochron", "hygrochron_2025_10min_per_well.csv")
wrcc_file = here("data",  "station_instrumentation", "climate", "Weather_2010_2025_10min_SagehenTower1.csv")

# Output Filenames
PET_wells_file = here("data", "et", "pet_wells_2025.csv")
PET_station_file = here("data", "et", "pet_station.csv")

# PET constants -----
lat_deg <- 39 + 25/60 + 57/3600  
elev_m <- 1931.5176
albedo_constant <- 0.23 #for short grass, default PM = 0.08 for open water
alphaPT_constant <- 1.26

# For PM only; IMPT z0 is aerodynamic roughness length, not veg height! 
# DO not use for now, commented out in param list for PM, using default
z0_meadow <- 0.6 #average roughness height of evaporative surface
z0_sedge <- 0.5 #roughness height in meters of evaporative surface
z0_willow <- 2 #roughness height in meters of evaporative surface
z0_herb <- 0.3 #roughness height in meters of evaporative surface

constants_PT <- list(
  Elev    = elev_m,
  lat_rad = lat_deg * pi / 180,
  lambda  = 2.45, #latent heat of vapor, ASCE Standard
  Gsc     = 0.0820, #solar constant
  sigma   = 4.903e-9, #Stepham-Boltzmann constant
  alphaPT = alphaPT_constant,
  G       = 0 #soil heat flux ignored for daily ET, relatively small compared to Rn
)

constants_PM <- list(
Elev    = elev_m,
lat_rad = lat_deg * pi / 180,
lambda  = 2.45, #latent heat of vapor, ASCE Standard
Gsc     = 0.0820, #solar constant
sigma   = 4.903e-9, #Stepham-Boltzmann constant
G       = 0, 
z       = 7.62 # height of wind instrument in meters; = 25ft 
)

# boundaries for validation of weather variables 
qc_bounds <- data.frame(
  variable = c("Tmax_C", "Tmin_C", "RHmax_pct", "RHmin_pct", "Precip_mm", 
               "Wind_ms", "Rs_Wm2"),
  lower = c(-45, -45, 0, 0, 0, 0, 0),
  upper = c(50, 50, 100, 100, 200, 90, 1800)
)

sentinel_na <- c(-100, -99, -999, -6999, -9999, 6999, 9999)

# ------ DEFINE FUNCTIONS ------

#' Validates PET-relevant columns of weather data
#' 
#' Checks each variable listed in `bounds` against a plausible physical range
#' and a list of missing-data (sentinel) codes. Invalid values are replaced
#' with NA. Variables listed in `clamp_vars` (by default, RH) have values
#' slightly outside their bounds set to the bound instead of NA.
#' 
#'
#' @return A list with two elements:
#'   $data  The input data frame with invalid values replaced by NA and clamp
#'          variables clamped. Same rows, same columns, same order as input.
#'   $log   one row per changed value: Date, row, variable, original, reason
validate_10min <- function(data, bounds, sentinels,
                           clamp_vars = c("RHmin_pct", "RHmax_pct"),
                           clamp_tol = 5){
  
  log          <- list()
  failed       <- matrix(FALSE, nrow(data), nrow(bounds))
  vars_checked <- character(0)
  
  for (i in seq_len(nrow(bounds))) {
    v <- bounds$variable[i]
    lo <- bounds$lower[i]
    hi <- bounds$upper[i]
    if (!v %in% names(data)) {
      warning("Column '", v, "' not found; skipped.", call. = FALSE)
      next
    }
    vars_checked <- c(vars_checked, v)
    x <- data[[v]]
    # Assign a reason to each problem value (NA = no problem)
    reason <- rep(NA_character_, length(x))
    reason[!is.na(x) & x %in% sentinels] <- "sentinel"
    if (v %in% clamp_vars) {
      near <- !is.na(x) & ((x < lo & x >= lo - clamp_tol) |
                             (x > hi & x <= hi + clamp_tol))
      reason[is.na(reason) & near] <- "clamped"
    }
    reason[is.na(reason) & !is.na(x) & (x < lo | x > hi)] <- "out of range"
    
    # Record every flagged value before changing it
    flagged <- !is.na(reason)
    if (any(flagged)) {
      log[[v]] <- data.frame(Date     = data$Date[flagged],
                             row      = which(flagged),
                             variable = v,
                             original = x[flagged],
                             reason   = reason[flagged])
    }
    
    # Apply changes
    clamp   <- reason %in% "clamped"
    bad     <- reason %in% c("sentinel", "out of range")
    x[clamp] <- pmin(pmax(x[clamp], lo), hi)
    x[bad]   <- NA
    failed[, i] <- bad
    data[[v]]   <- x
  }
  list(data = data, log = bind_rows(log))
}

#' Summary log of PET-relevant data for Quality Control
#' 
#' @Arguments
#'   log        QC log (from validate_10min, check_temperature, or both combined)
#'   n_records  total number of 10-minute records, i.e. nrow() of the input data
#'  top_n      number of worst days to display
#'
#' Example followup queries:
#' subset(qc$log, Date == as.Date("2025-08-29"))       # one day
#' subset(qc$log, variable == "Tmin_C")                # one variable
#'
#'  @returns 
#'   $by_variable  counts by variable and reason, with % of all records
#'   $by_day       days with the most values set to NA
qc_summary <- function(log, n_records, top_n = 10) {
  if (nrow(log) == 0) {
    message("QC: no values flagged.")
    return(invisible(NULL))
  }
  
  by_variable <- log %>%
    count(variable, reason, name = "n_values") %>%
    mutate(pct_of_records = round(100 * n_values / n_records, 3))
  
  by_day <- log %>%
    filter(reason != "clamped") %>%
    group_by(Date) %>%
    summarise(n_set_NA  = n(),
              variables = paste(sort(unique(variable)), collapse = ", "),
              reasons   = paste(sort(unique(reason)), collapse = ", "),
              .groups   = "drop") %>%
    arrange(desc(n_set_NA))
  
  cat("\n=== QC summary by variable ===\n")
  print(as.data.frame(by_variable), row.names = FALSE)
  cat("\nTotal set to NA:", sum(log$reason != "clamped"),
      "| Total clamped:", sum(log$reason == "clamped"),
      "| Days affected:", nrow(by_day), "\n")
  cat("\n=== Days with most values set to NA (top", top_n, ") ===\n")
  print(as.data.frame(head(by_day, top_n)), row.names = FALSE)
  
  # returns counts/reasons per variable and per day
  # for followup query if issues/concerns
  # but without further auto-printout
  invisible(list(by_variable = by_variable, by_day = by_day))
}

# ------ MAIN PROCEDURAL SCRIPT ------

# Read hygro data (from wells) -----
data <- read_csv(hygrochron_file) %>%
  mutate(
    #datetime = mdy_hms(datetime),
    Date = as.Date(datetime)
  )
# Read WRCC data (from weather station) ------
wrcc_data <- read_csv(
  wrcc_file,
  na = "-999",
  show_col_types = FALSE
) %>%
  mutate(
    # Parse the 'time' column directly from CSV
    datetime = mdy_hm(time),
    Date = as.Date(datetime),
    
    # Map CSV column names
    # Using Rs_Wm2 b/c total solar in MJ/m2 seems too low when summed for day
    Tmax_C    = as.numeric(`air-temp-max-degc`),
    Tmin_C    = as.numeric(`air-temp-min-degc`),
    RHmax_pct = as.numeric(`relative-humidity-max-pct`),
    RHmin_pct = as.numeric(`relative-humidity-min-pct`),
    Rs_Wm2    = as.numeric(`total-solar-radiation-avg-wm-2`),
    #Solar_MJ  = as.numeric(`total-solar-radiation-daily-tot-mjm-2`), #halved?
    Precip_mm = as.numeric(`precipitation-geonor-mm`),
    Wind_ms   = as.numeric(`wind-speed-25-ft-avg-ms`)
  )

head(wrcc_data)
tail(wrcc_data)

# Validate WRCC data
qc_data <- validate_10min(wrcc_data, qc_bounds, sentinel_na)
# Validation report
qc_summary(qc_data$log,nrow(wrcc_data))
# Substitute corrected data
wrcc_data_preQC <- wrcc_data
wrcc_data <- qc_data$data

# Daily summary per well -----
daily_hygro <- data %>%
  group_by(well_id, Date) %>%
  summarise(
    Tmax  = max(temperature_C, na.rm = TRUE),
    Tmin  = min(temperature_C, na.rm = TRUE),
    RHmax = max(RH_pct, na.rm = TRUE),
    RHmin = min(RH_pct, na.rm = TRUE),
    .groups = "drop"
  )

# Daily weather station data -----
daily_wrcc <- wrcc_data %>%
  group_by(Date) %>%
  summarise(
    # Sum pre-calculated MJ intervals to get total daily solar energy (Rs)
    #Rs = sum(Solar_MJ, na.rm = TRUE), #incoming solar
    # Daily solar energy in MJ/m2: mean W/m2 x 86400 s / 1e6 = MJ/m2/day
    Rs         = mean(Rs_Wm2, na.rm = TRUE) * 0.0864,
    Precip_mm  = sum(Precip_mm, na.rm = TRUE),
    # Gather station specific configurations for standalone station PET calculation
    Tmax_station  = max(Tmax_C, na.rm = TRUE),
    Tmin_station  = min(Tmin_C, na.rm = TRUE),
    RHmax_station = max(RHmax_pct, na.rm = TRUE),
    RHmin_station = min(RHmin_pct, na.rm = TRUE),
    uz            = mean(Wind_ms, na.rm = TRUE),
    .groups = "drop"
  ) %>%
  # Filter out rows where station data is entirely missing to avoid -Inf errors
  filter(!is.infinite(Tmax_station) & !is.infinite(RHmax_station))

head(daily_wrcc)

# Merge hygro into wrcc -----
daily_by_well <- daily_hygro %>%
  # Only pull Rs and Precip_mm to keep well data isolated
  left_join(daily_wrcc %>% select(Date, Rs, Precip_mm, uz), by = "Date") %>%
  arrange(well_id, Date) %>%
  group_by(well_id, Date) %>%
  summarise(
    Tmax = mean(Tmax, na.rm = TRUE),
    Tmin = mean(Tmin, na.rm = TRUE),
    RHmax = mean(RHmax, na.rm = TRUE),
    RHmin = mean(RHmin, na.rm = TRUE),
    Rs = mean(Rs, na.rm = TRUE),
    Precip_mm = mean(Precip_mm, na.rm = TRUE),
    uz = mean(uz, na.rm = TRUE),
    .groups = "drop"
  ) %>%
  filter(
    !is.na(Tmin) & !is.na(Tmax) & !is.na(RHmin) & !is.na(RHmax) & !is.na(Rs),
    Tmin <= Tmax,     
    RHmin >= 0,       
    RHmin <= RHmax,   
    Rs >= 0           
  ) %>%
  mutate(
    RHmax = ifelse(RHmax > 100, 100, RHmax),
    RHmin = ifelse(RHmin > 100, 100, RHmin)
  ) %>%
  mutate(
    Year  = year(Date),
    Month = month(Date),
    Day   = day(Date)
  )

head(daily_by_well)

# Run PET per well -----
wells <- unique(daily_by_well$well_id)
results_list <- list()

for (w in wells) {
  cat("Running well:", w, "\n")
  
  df_well <- daily_by_well %>%
    filter(well_id == w) %>%
    arrange(Date)
  
  # ensure no duplicate dates
  df_well <- df_well %>%
    group_by(Date) %>%
    summarise(
      Tmax = mean(Tmax, na.rm = TRUE),
      Tmin = mean(Tmin, na.rm = TRUE),
      RHmax = mean(RHmax, na.rm = TRUE),
      RHmin = mean(RHmin, na.rm = TRUE),
      Rs = mean(Rs, na.rm = TRUE),
      uz = mean(uz, na.rm = TRUE),
      .groups = "drop"
    ) %>%
    mutate(
      Year  = year(Date),
      Month = month(Date),
      Day   = day(Date)
    )
  
  df_well <- df_well %>%
    arrange(Date) %>%
    slice(3:(n() - 2))
  
  # format for ET package, ReadInputs is part of Evapotranspiration library
  data_formatted <- ReadInputs(
      varnames = c("Tmax", "Tmin", "RHmax", "RHmin", "Rs", "uz"),
      climatedata = df_well,
      constants = constants_PT,
      stopmissing = c(10, 10, 10),
      timestep = "daily"
  )

  # run PET via PT (by well)
  res_PT <- ET.PriestleyTaylor(
    data = data_formatted,
    constants = constants_PT,
    ts = "daily",
    solar = "data",
    alpha = albedo_constant,
    message = "yes"
  )
  
  #run PET via PM (by well)
  res_PM <- ET.PenmanMonteith(
    data = data_formatted,
    constants = constants_PM,
    ts = "daily",
    solar = "data",
    wind = "yes",
    alpha = albedo_constant,
    crop="tall", #for ASCE-EWRI (Allen et al 2005) formula, tall crop = alfalfa
    # test JN 12/17/2026
    # z0 = z0_meadow,
    message = "yes"
  )
  
  # store results
  results_list[[w]] <- data.frame(
    Date = df_well$Date,
    well_id = w,
    PET_PT_mm_day = res_PT$ET.Daily,
    PET_PM_mm_day = res_PM$ET.Daily
  )
}

# Combine results -----
pet_by_well <- do.call(rbind, results_list)

# check
head(pet_by_well)

# Add group variables -----
pet_by_well <- pet_by_well %>%
  left_join(
    daily_by_well %>% select(Date, well_id, Precip_mm),
    by = c("Date", "well_id")
  ) %>%
  mutate(
    vegetation = case_when(
      substr(well_id, 2, 2) == "W" ~ "Willow",
      substr(well_id, 2, 2) == "H" ~ "Herbaceous",
      substr(well_id, 2, 2) == "E" ~ "Sedge",
      TRUE ~ NA_character_
    ),
    site = case_when(
      substr(well_id, 1, 1) == "E" ~ "East",
      substr(well_id, 1, 1) == "K" ~ "Kiln",
      TRUE ~ NA_character_
    ),
    geomorph = case_when(
      substr(well_id, 3, 3) == "R" ~ "Riparian",
      substr(well_id, 3, 3) == "T" ~ "Terrace",
      substr(well_id, 3, 3) == "F" ~ "Fan",
      TRUE ~ NA_character_
    )
  )

pet_by_well <- pet_by_well %>%
  mutate(
    vegetation = factor(vegetation,
                        levels = c("Willow", "Herbaceous", "Sedge"))
  )


# Export well-specific data -----
write_csv(pet_by_well, PET_wells_file)

cat("Export complete!\n")


# Calculate PET for the station -----
cat("Running station-only PET...\n")

# 1. Map aggregated station data to standard ET package names
daily_station <- daily_wrcc %>%
  select(
    Date, 
    Tmax = Tmax_station, 
    Tmin = Tmin_station, 
    RHmax = RHmax_station, 
    RHmin = RHmin_station, 
    Rs,
    uz
  ) %>%
  # Filter out any faulty or missing data before running PET
  filter(
    !is.na(Tmin) & !is.na(Tmax) & !is.na(RHmin) & !is.na(RHmax) & !is.na(Rs),
    Tmin <= Tmax,     # Temp min cannot be higher than Temp max
    RHmin >= 0,       # RH cannot be negative
    RHmin <= RHmax,   # RH min cannot be higher than RH max
    Rs >= 0,           # Solar radiation cannot be negative
    uz >= 0, 
  ) %>%
  # Cap RH at 100% 
  mutate(
    RHmax = ifelse(RHmax > 100, 100, RHmax),
    RHmin = ifelse(RHmin > 100, 100, RHmin)
  ) %>%
  mutate(
    Year  = year(Date),
    Month = month(Date),
    Day   = day(Date)
  ) %>%
  arrange(Date) %>%
  slice(3:(n() - 2))

# 2. Format inputs for the Evapotranspiration package
station_formatted <- ReadInputs(
  varnames = c("Tmax", "Tmin", "RHmax", "RHmin", "Rs", "uz"),
  climatedata = daily_station,
  constants = constants_PT, 
  stopmissing = c(10, 10, 10),
  timestep = "daily"
)

# 3. Calculate PET via PT for station data
res_station_PT <- ET.PriestleyTaylor(
  data = station_formatted,
  constants = constants_PT,
  ts = "daily",
  solar = "data",
  alpha = albedo_constant,
  message = "yes"
)


#run PET via PM (for station data)
res_station_PM <- ET.PenmanMonteith(
  data = station_formatted,
  constants = constants_PM,
  ts = "daily",
  solar = "data",
  wind = "yes",
  alpha = albedo_constant,
  crop="tall", #for ASCE-EWRI formula (Allen et al 2005), tall crop = alfalfa
  z0 = z0_meadow,
  message = "yes"
)

# 4. Join PM + PT calcs into a clean dataframe
pet_station_results <- data.frame(
  Date = daily_station$Date,
  Site = "SagehenTower1",
  PET_PT_mm_day = res_station_PT$ET.Daily,
  PET_PM_mm_day = res_station_PM$ET.Daily
)

# 5. Export to a separate CSV
write_csv(pet_station_results, PET_station_file)

cat("Station PET calculation and export complete!\n")

# # =========================================================
# # STEP 9: SUMMARIES
# # =========================================================

# overall
overall_daily <- pet_by_well %>%
  group_by(Date) %>%
  summarise(
    mean_PET = mean(PET_PM_mm_day, na.rm = TRUE),
    Precip_mm = mean(Precip_mm, na.rm = TRUE),
    .groups = "drop"
  ) %>%
  arrange(Date)

# vegetation
veg_mean_pet <- pet_by_well %>%
  group_by(Date, vegetation) %>%
  summarise(
    mean_PET = mean(PET_PM_mm_day, na.rm = TRUE),
    Precip_mm = mean(Precip_mm, na.rm = TRUE),
    .groups = "drop"
  ) %>%
  arrange(vegetation, Date) %>%
  group_by(vegetation) %>%
  mutate(
    cum_PET = cumsum(mean_PET)
  ) %>%
  ungroup()

veg_cum_precip <- overall_daily %>%
  mutate(cum_Precip = cumsum(Precip_mm)) %>%
  select(Date, cum_Precip)

# geomorph
geom_mean_pet <- pet_by_well %>%
  group_by(Date, geomorph) %>%
  summarise(
    mean_PET = mean(PET_PM_mm_day, na.rm = TRUE),
    Precip_mm = mean(Precip_mm, na.rm = TRUE),
    .groups = "drop"
  ) %>%
  arrange(geomorph, Date) %>%
  group_by(geomorph) %>%
  mutate(
    cum_PET = cumsum(mean_PET)
  ) %>%
  ungroup()

geom_cum_precip <- overall_daily %>%
  mutate(cum_Precip = cumsum(Precip_mm)) %>%
  select(Date, cum_Precip)

# =========================================================
# STEP 9: OVERALL PLOT
# one overall plot all time series + daily precipitation
# =========================================================
ggplot() +
  geom_col(
    data = overall_daily,
    aes(x = Date, y = Precip_mm),
    fill = "grey70",
    alpha = 0.6
  ) +
  geom_line(
    data = pet_by_well,
    aes(x = Date, y = PET_PM_mm_day, group = well_id, color = vegetation),
    linewidth = 0.7,
    alpha = 0.65
  ) +
  scale_color_manual(values = c(
    "Willow" = "#C99800",
    "Herbaceous" = "#2E8B57",
    "Sedge" = "#2C7FB8"
  )) +
  theme_minimal() +
  labs(
    title = "Daily PET Across All Wells with Daily Precipitation",
    x = "Date",
    y = "unit = mm",
    color = "Vegetation"
  )

# =========================================================
# STEP 10: VEGETATION PLOTS
# one mean plot + precip
# one cumulative plot + cumulative precip
# =========================================================
ggplot() +
  geom_col(
    data = overall_daily,
    aes(x = Date, y = Precip_mm),
    fill = "grey70",
    alpha = 0.6
  ) +
  geom_line(
    data = veg_mean_pet,
    aes(x = Date, y = mean_PET, color = vegetation),
    linewidth = 1.2
  ) +
  scale_color_manual(values = c(
    "Willow" = "#C99800",
    "Herbaceous" = "#2E8B57",
    "Sedge" = "#2C7FB8"
  )) +
  theme_minimal() +
  labs(
    title = "Mean Daily PET by Vegetation with Daily Precipitation",
    x = "Date",
    y = "unit = mm",
    color = "Vegetation"
  )

ggplot() +
  geom_line(
    data = veg_cum_precip,
    aes(x = Date, y = cum_Precip),
    color = "grey50",
    linewidth = 1,
    linetype = "dashed"
  ) +
  geom_line(
    data = veg_mean_pet,
    aes(x = Date, y = cum_PET, color = vegetation),
    linewidth = 1.2
  ) +
  scale_color_manual(values = c(
    "Willow" = "#C99800",
    "Herbaceous" = "#2E8B57",
    "Sedge" = "#2C7FB8"
  )) +
  theme_minimal() +
  labs(
    title = "Cumulative PET by Vegetation with Cumulative Precipitation",
    x = "Date",
    y = "Cumulative Value (mm)",
    color = "Vegetation"
  )

# =========================================================
# STEP 11: GEOMORPH PLOTS
# one mean plot + precip
# one cumulative plot + cumulative precip
# =========================================================
ggplot() +
  geom_col(
    data = overall_daily,
    aes(x = Date, y = Precip_mm),
    fill = "grey70",
    alpha = 0.6
  ) +
  geom_line(
    data = geom_mean_pet,
    aes(x = Date, y = mean_PET, color = geomorph),
    linewidth = 1.2
  ) +
  scale_color_manual(values = c(
    "Riparian" = "#1B9E77",
    "Terrace" = "#D95F02",
    "Fan" = "#7570B3"
  )) +
  theme_minimal() +
  labs(
    title = "Mean Daily PET by Geomorph with Daily Precipitation",
    x = "Date",
    y = "unit = mm",
    color = "Geomorph"
  )

ggplot() +
  geom_line(
    data = geom_cum_precip,
    aes(x = Date, y = cum_Precip),
    color = "grey50",
    linewidth = 1,
    linetype = "dashed"
  ) +
  geom_line(
    data = geom_mean_pet,
    aes(x = Date, y = cum_PET, color = geomorph),
    linewidth = 1.2
  ) +
  scale_color_manual(values = c(
    "Riparian" = "#1B9E77",
    "Terrace" = "#D95F02",
    "Fan" = "#7570B3"
  )) +
  theme_minimal() +
  labs(
    title = "Cumulative PET by Geomorph with Cumulative Precipitation",
    x = "Date",
    y = "Cumulative Value (mm)",
    color = "Geomorph"
  )

# =========================================================
# STEP 12: VEGETATION DIFFERENCE PLOTS
# reference = Willow
# one daily difference plot
# one cumulative difference plot
# =========================================================
veg_wide <- veg_mean_pet %>%
  select(Date, vegetation, mean_PET) %>%
  tidyr::pivot_wider(names_from = vegetation, values_from = mean_PET)

print(names(veg_wide))
print(summary(veg_wide))

veg_wide <- veg_wide %>%
  mutate(
    diff_Willow_Herbaceous = Willow - Herbaceous,
    diff_Willow_Sedge = Willow - Sedge
  )

veg_diff_long <- veg_wide %>%
  select(Date, diff_Willow_Herbaceous, diff_Willow_Sedge) %>%
  pivot_longer(
    cols = starts_with("diff"),
    names_to = "comparison",
    values_to = "diff_value"
  )

ggplot(veg_diff_long, aes(x = Date, y = diff_value, color = comparison)) +
  geom_line(linewidth = 1) +
  geom_hline(yintercept = 0, linetype = "dashed") +
  scale_color_manual(values = c(
    "diff_Willow_Herbaceous" = "#2E8B57",
    "diff_Willow_Sedge" = "#2C7FB8"
  )) +
  theme_minimal() +
  labs(
    title = "Daily PET Difference from Willow",
    x = "Date",
    y = "PET Difference (mm/day)",
    color = "Comparison"
  )

veg_cum_diff <- veg_wide %>%
  arrange(Date) %>%
  mutate(
    cum_diff_Willow_Herbaceous = cumsum(ifelse(is.na(diff_Willow_Herbaceous), 0, diff_Willow_Herbaceous)),
    cum_diff_Willow_Sedge = cumsum(ifelse(is.na(diff_Willow_Sedge), 0, diff_Willow_Sedge))
  )

ggplot(veg_cum_diff, aes(x = Date)) +
  geom_line(aes(y = cum_diff_Willow_Herbaceous, color = "Herbaceous"), linewidth = 1.2) +
  geom_line(aes(y = cum_diff_Willow_Sedge, color = "Sedge"), linewidth = 1.2) +
  geom_hline(yintercept = 0, linetype = "dashed") +
  scale_color_manual(values = c(
    "Herbaceous" = "#2E8B57",
    "Sedge" = "#2C7FB8"
  )) +
  theme_minimal() +
  labs(
    title = "Cumulative PET Difference from Willow",
    x = "Date",
    y = "Cumulative Difference (mm)",
    color = "Vegetation"
  )

# =========================================================
# STEP 13: VEGETATION DIFFERENCE FROM OVERALL MEAN
# daily + cumulative
# =========================================================
veg_mean_all <- veg_mean_pet %>%
  group_by(Date) %>%
  summarise(
    overall_mean = mean(mean_PET, na.rm = TRUE),
    .groups = "drop"
  )

veg_mean_ref <- veg_mean_pet %>%
  left_join(veg_mean_all, by = "Date") %>%
  mutate(
    diff_from_mean = mean_PET - overall_mean
  ) %>%
  arrange(vegetation, Date) %>%
  group_by(vegetation) %>%
  mutate(
    cum_diff = cumsum(ifelse(is.na(diff_from_mean), 0, diff_from_mean))
  ) %>%
  ungroup()

ggplot(veg_mean_ref, aes(x = Date, y = diff_from_mean, color = vegetation)) +
  geom_line(linewidth = 1.1) +
  geom_hline(yintercept = 0, linetype = "dashed") +
  scale_color_manual(values = c(
    "Willow" = "#C99800",
    "Herbaceous" = "#2E8B57",
    "Sedge" = "#2C7FB8"
  )) +
  theme_minimal() +
  labs(
    title = "Daily PET Difference from Overall Mean (Vegetation)",
    x = "Date",
    y = "PET Difference (mm/day)",
    color = "Vegetation"
  )

ggplot(veg_mean_ref, aes(x = Date, y = cum_diff, color = vegetation)) +
  geom_line(linewidth = 1.2) +
  geom_hline(yintercept = 0, linetype = "dashed") +
  scale_color_manual(values = c(
    "Willow" = "#C99800",
    "Herbaceous" = "#2E8B57",
    "Sedge" = "#2C7FB8"
  )) +
  theme_minimal() +
  labs(
    title = "Cumulative PET Difference from Overall Mean (Vegetation)",
    x = "Date",
    y = "Cumulative Difference (mm)",
    color = "Vegetation"
  )

# =========================================================
# STEP 14: GEOMORPH DIFFERENCE PLOTS
# reference = Riparian
# one daily difference plot
# one cumulative difference plot
# =========================================================
geom_wide <- geom_mean_pet %>%
  select(Date, geomorph, mean_PET) %>%
  tidyr::pivot_wider(names_from = geomorph, values_from = mean_PET)

print(names(geom_wide))
print(summary(geom_wide))

geom_wide <- geom_wide %>%
  mutate(
    diff_Riparian_Terrace = Riparian - Terrace,
    diff_Riparian_Fan = Riparian - Fan
  )

geom_diff_long <- geom_wide %>%
  select(Date, diff_Riparian_Terrace, diff_Riparian_Fan) %>%
  pivot_longer(
    cols = starts_with("diff"),
    names_to = "comparison",
    values_to = "diff_value"
  )

ggplot(geom_diff_long, aes(x = Date, y = diff_value, color = comparison)) +
  geom_line(linewidth = 1) +
  geom_hline(yintercept = 0, linetype = "dashed") +
  scale_color_manual(values = c(
    "diff_Riparian_Terrace" = "#D95F02",
    "diff_Riparian_Fan" = "#7570B3"
  )) +
  theme_minimal() +
  labs(
    title = "Daily PET Difference from Riparian",
    x = "Date",
    y = "PET Difference (mm/day)",
    color = "Comparison"
  )

geom_cum_diff <- geom_wide %>%
  arrange(Date) %>%
  mutate(
    cum_diff_Riparian_Terrace = cumsum(ifelse(is.na(diff_Riparian_Terrace), 0, diff_Riparian_Terrace)),
    cum_diff_Riparian_Fan = cumsum(ifelse(is.na(diff_Riparian_Fan), 0, diff_Riparian_Fan))
  )

ggplot(geom_cum_diff, aes(x = Date)) +
  geom_line(aes(y = cum_diff_Riparian_Terrace, color = "Terrace"), linewidth = 1.2) +
  geom_line(aes(y = cum_diff_Riparian_Fan, color = "Fan"), linewidth = 1.2) +
  geom_hline(yintercept = 0, linetype = "dashed") +
  scale_color_manual(values = c(
    "Terrace" = "#D95F02",
    "Fan" = "#7570B3"
  )) +
  theme_minimal() +
  labs(
    title = "Cumulative PET Difference from Riparian",
    x = "Date",
    y = "Cumulative Difference (mm)",
    color = "Geomorph"
  )

# =========================================================
# STEP 15: GEOMORPH DIFFERENCE FROM OVERALL MEAN
# daily + cumulative
# =========================================================
geom_mean_all <- geom_mean_pet %>%
  group_by(Date) %>%
  summarise(
    overall_mean = mean(mean_PET, na.rm = TRUE),
    .groups = "drop"
  )

geom_mean_ref <- geom_mean_pet %>%
  left_join(geom_mean_all, by = "Date") %>%
  mutate(
    diff_from_mean = mean_PET - overall_mean
  ) %>%
  arrange(geomorph, Date) %>%
  group_by(geomorph) %>%
  mutate(
    cum_diff = cumsum(ifelse(is.na(diff_from_mean), 0, diff_from_mean))
  ) %>%
  ungroup()

ggplot(geom_mean_ref, aes(x = Date, y = diff_from_mean, color = geomorph)) +
  geom_line(linewidth = 1.1) +
  geom_hline(yintercept = 0, linetype = "dashed") +
  scale_color_manual(values = c(
    "Riparian" = "#1B9E77",
    "Terrace" = "#D95F02",
    "Fan" = "#7570B3"
  )) +
  theme_minimal() +
  labs(
    title = "Daily PET Difference from Overall Mean (Geomorph)",
    x = "Date",
    y = "PET Difference (mm/day)",
    color = "Geomorph"
  )

ggplot(geom_mean_ref, aes(x = Date, y = cum_diff, color = geomorph)) +
  geom_line(linewidth = 1.2) +
  geom_hline(yintercept = 0, linetype = "dashed") +
  scale_color_manual(values = c(
    "Riparian" = "#1B9E77",
    "Terrace" = "#D95F02",
    "Fan" = "#7570B3"
  )) +
  theme_minimal() +
  labs(
    title = "Cumulative PET Difference from Overall Mean (Geomorph)",
    x = "Date",
    y = "Cumulative Difference (mm)",
    color = "Geomorph"
  )





