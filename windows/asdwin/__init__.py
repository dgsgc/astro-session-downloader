"""Astro Session Downloader for Windows: the tray icon, which runs the downloader itself.

The installed layout (per user, no admin rights needed):

    %LOCALAPPDATA%\\Programs\\Astro Session Downloader\\
        python\\              Python 3.12 with smbprotocol, Pillow and pystray
        app\\asd\\            the downloader, the same code as everywhere else
        app\\asdwin\\         this package
        icon.ico, VERSION, BUILD

    %APPDATA%\\Astro Session Downloader\\     config.toml, asd.log, history.json, logs\\

`pythonw -m asdwin.tray` starts at login (a Run entry in the registry), shows the tray icon and
runs the daily schedule and the settings page (http://localhost:8090) in the same process.
Unlike Astro Rig Monitor, which must run all night, the downloader only has to be running in
the morning, so it needs no scheduled task.
"""
