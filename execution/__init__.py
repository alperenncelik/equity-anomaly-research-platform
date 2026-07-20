"""execution -- configurable live execution mode (submission timing + order type).

Step B of the execution-cost-reduction effort. Pure decision logic lives in execution.mode; the
integration points (settings, order builder TIF, approval callback, deferred scheduler job) call
into it. Default mode is market_on_open (today's behaviour, byte-equivalent).
"""
