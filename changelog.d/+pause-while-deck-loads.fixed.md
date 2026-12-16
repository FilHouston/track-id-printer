The pause while a deck loads a track now holds back every request to the
players: the loading state reaches the reader before a new read is queued,
a pause that starts during the rate-limit wait is honoured, and RPC retries
and portmapper lookups wait for the end of the pause as well. Before, a read
could still go out while a deck was loading.
