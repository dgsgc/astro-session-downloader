# A pretend ASIAIR, for testing the downloader without a rig: the "EMMC Images" share (guest,
# read-only, SMB) and the guiding event stream (port 4400). See README.md in this folder.
FROM debian:bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends samba python3 \
 && rm -rf /var/lib/apt/lists/*
COPY smb.conf /etc/samba/smb.conf
COPY guiding.py asiair.py /usr/local/bin/
RUN chmod +x /usr/local/bin/asiair.py && ln -s /usr/local/bin/asiair.py /usr/local/bin/asiair \
 && mkdir -p /emmc/Autorun/Light /emmc/Plan/Light /emmc/Live /emmc/Preview
EXPOSE 445 4400
CMD ["sh", "-c", "smbd --foreground --no-process-group --debug-stdout & exec python3 /usr/local/bin/guiding.py"]
