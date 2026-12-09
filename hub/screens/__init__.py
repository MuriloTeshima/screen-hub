# SPDX-License-Identifier: GPL-3.0-or-later
#
# Registry of the screens available in the Screen Hub. To add a screen: create a module with a Screen
# subclass and add it to this list (the order here is the default rotation order).

from hub.screens.calendar import CalendarScreen
from hub.screens.clock import ClockScreen
from hub.screens.discord import DiscordScreen
from hub.screens.forecast import ForecastScreen
from hub.screens.github import GitHubScreen
from hub.screens.markets import MarketsScreen
from hub.screens.media import MediaScreen
from hub.screens.network import NetworkScreen
from hub.screens.pc import PcScreen
from hub.screens.pomodoro import PomodoroScreen
from hub.screens.slideshow import SlideshowScreen
from hub.screens.spotify import SpotifyScreen
from hub.screens.steam import SteamScreen
from hub.screens.timer import TimerScreen

SCREENS = [ClockScreen, ForecastScreen, CalendarScreen, MarketsScreen, GitHubScreen, PcScreen, NetworkScreen,
           SpotifyScreen, MediaScreen, SteamScreen, DiscordScreen, SlideshowScreen,
           PomodoroScreen, TimerScreen]
