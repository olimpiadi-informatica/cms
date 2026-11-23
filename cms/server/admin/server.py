#!/usr/bin/env python3

# Contest Management System - http://cms-dev.github.io/
# Copyright © 2010-2013 Giovanni Mascellani <mascellani@poisson.phc.unipi.it>
# Copyright © 2010-2017 Stefano Maggiolo <s.maggiolo@gmail.com>
# Copyright © 2010-2012 Matteo Boscariol <boscarim@hotmail.com>
# Copyright © 2012-2016 Luca Wehrstedt <luca.wehrstedt@gmail.com>
# Copyright © 2014 Artem Iglikov <artem.iglikov@gmail.com>
# Copyright © 2014 Fabian Gundlach <320pointsguy@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

"""Web server for administration of contests.

"""

from datetime import datetime
import logging

from sqlalchemy import func, not_, literal_column

from cms import config, ServiceCoord, get_service_shards
from cms.db import SessionGen, Dataset, Submission, SubmissionResult, Task
from cms.io import WebService, rpc_method
from cms.service import EvaluationService
from cmscommon.binary import hex_to_bin
from .authentication import AWSAuthMiddleware
from .handlers import HANDLERS
from .jinja2_toolbox import AWS_ENVIRONMENT
from .rpc_authorization import rpc_authorization_checker


logger = logging.getLogger(__name__)


class AdminWebServer(WebService):
    """Service that runs the web server serving the managers.

    """
    def __init__(self, shard: int):
        parameters = {
            "static_files": [("cms.server", "static"),
                             ("cms.server.admin", "static")],
            "cookie_secret": hex_to_bin(config.web_server.secret_key),
            "debug": config.web_server.tornado_debug,
            "num_proxies_used": config.admin_web_server.num_proxies_used,
            "auth_middleware": AWSAuthMiddleware,
            "rpc_enabled": True,
            "rpc_auth": self.is_rpc_authorized,
            "xsrf_cookies": True,
        }
        super().__init__(
            config.admin_web_server.listen_port,
            HANDLERS,
            parameters,
            shard=shard,
            listen_address=config.admin_web_server.listen_address)
        self.auth_handler: AWSAuthMiddleware

        self.jinja2_environment = AWS_ENVIRONMENT

        # A list of pending notifications.
        self.notifications: list[tuple[datetime, str, str]] = []

        self.admin_web_server = self.connect_to(
            ServiceCoord("AdminWebServer", 0))
        self.evaluation_service = self.connect_to(
            ServiceCoord("EvaluationService", 0))
        self.scoring_service = self.connect_to(
            ServiceCoord("ScoringService", 0))

        ranking_enabled = len(config.proxy_service.rankings) > 0
        self.proxy_service = self.connect_to(
            ServiceCoord("ProxyService", 0),
            must_be_present=ranking_enabled)

        self.resource_services = []
        for i in range(get_service_shards("ResourceService")):
            self.resource_services.append(self.connect_to(
                ServiceCoord("ResourceService", i)))
        self.logservice = self.connect_to(ServiceCoord("LogService", 0))

    def is_rpc_authorized(self, service: str, shard: int, method: str):
        return rpc_authorization_checker(self.auth_handler.admin_id,
                                         service, shard, method)

    def add_notification(self, timestamp: datetime, subject: str, text: str):
        """Store a new notification to send at the first
        opportunity (i.e., at the first request for db notifications).

        timestamp: the time of the notification.
        subject: subject of the notification.
        text: body of the notification.

        """
        self.notifications.append((timestamp, subject, text))

    @staticmethod
    @rpc_method
    def submissions_status(contest_id: int | None) -> dict:
        """Returns a dictionary of statistics about the number of
        submissions on a specific status in the given contest.

        Disabled to avoid slow full-table scans on large databases.

        """
        return {
            "compiling": 0,
            "max_compilations": 0,
            "compilation_fail": 0,
            "evaluating": 0,
            "max_evaluations": 0,
            "scoring": 0,
            "scored": 0,
            "total": 0,
        }
