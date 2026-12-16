A Bluetooth or serial connection that breaks while a receipt is being sent
is no longer retried by itself, which could print a duplicate. Such a
receipt counts as printed for the cooldown and the limit.
