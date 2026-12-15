PM PHOTO SORTER
===============
Sorts site photos into one folder per Permanent Mark (PM), split by day into
START (morning) and END (afternoon), using the GPS and time stored in each photo.
It also makes a map you can open in your web browser.

WHAT YOU NEED
  1. A folder containing the photos (taken with GPS/location turned on).
  2. The control point CSV (the file listing the PMs and their coordinates).

HOW TO RUN
  1. Copy "PM Photo Sorter.exe" to the computer (or run it from the USB).
  2. Double-click it.
  3. First time only, Windows may say "Windows protected your PC".
     Click "More info", then "Run anyway". This is normal for small
     in-house programs that are not code-signed.
  4. A small window asks for three things:
        - the photo folder   (paste the path, or click Browse)
        - the control CSV    (paste the path, or click Browse)
        - the search radius in metres (30 is a good starting point)
  5. Click "Sort photos". A black window shows progress. Wait for the
     "Finished" box, then click "Open map" if you want to see the map.

WHERE THE RESULTS GO
  A folder called "sorted", next to your photos folder:
     PM1234\2026-11-24\START\   photos taken before 12:00 (set up)
     PM1234\2026-11-24\END\     photos taken after 12:00 (pack down)
     _unmatched\                photos not within the radius of any PM
     _no_gps\                   photos with no location data
     survey_map.html            double-click to open the map
     photo_assignments.csv      list of every photo and where it went
  Your original photos are copied, never changed or deleted.
  Running it again? Delete the old "sorted" folder first.

THE END-OF-RUN MESSAGE
  It tells you which PMs got no photos, and which days have a START but no
  END photo (or the other way round) - worth checking on site.

IF SOMETHING GOES WRONG
  - "Photo folder / CSV not found": check the path, or use Browse.
  - "No PM points found": the CSV needs cells like PM1234.
  - Photos all in _no_gps: location was off when they were taken, or they were
    sent through an app (WhatsApp, email) that strips location data.
  - Wrong day/session: the camera/phone clock or time zone was wrong.
  Otherwise take a photo of the error message and send it to Sam.
