import usb_cdc

# Expose the console (REPL) and a second CDC data port for the indicator bridge.
usb_cdc.enable(console=True, data=True)
