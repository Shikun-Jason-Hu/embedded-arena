"""Drivers for analog hardware.

The acquisition module coordinates the PiKa session and Siglent scope.
Instrument drivers use SCPI over TCP or USBTMC. Importing this package
alone opens no devices and does not load the optional VISA backend.
"""
